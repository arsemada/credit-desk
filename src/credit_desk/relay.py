"""Optional Sim Hours Relay transport worker for running behind NAT.

Usage:
    python -m credit_desk.relay

Requires `SIMHOURS_RELAY_URL` and `SIMHOURS_RELAY_KEY` in `.env` or environment.
Polls `endpoint_inbox_next`, acknowledges via `endpoint_inbox_ack`, dispatches
`describe`, `start_session`, `deliver`, `status`, and `stop` to `CreditDeskOperator`,
and replies via `endpoint_reply`.

Long-polling uses a dedicated HTTP/MCP client so `endpoint_reply` and
`endpoint_inbox_ack` never queue behind an in-flight `endpoint_inbox_next`.
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

import httpx

from credit_desk.config import Settings, load_settings
from credit_desk.desk_client import MCPStreamableHTTPTransport, ToolCallError
from credit_desk.models import (
    DeliverRequest,
    StartSessionRequest,
    StatusRequest,
    StopRequest,
)
from credit_desk.operator import CreditDeskOperator, public_dump
from credit_desk.tracing import CreditDeskTracer

logger = logging.getLogger(__name__)


def create_relay_transports(
    *,
    base_url: str,
    token: str,
    timeout_s: float = 35.0,
) -> tuple[MCPStreamableHTTPTransport, MCPStreamableHTTPTransport]:
    """Return separate poll and reply/ack MCP clients."""
    poll_relay = MCPStreamableHTTPTransport(base_url=base_url, token=token, timeout_s=timeout_s)
    reply_relay = MCPStreamableHTTPTransport(base_url=base_url, token=token, timeout_s=timeout_s)
    return poll_relay, reply_relay


async def _reset_transport(relay: MCPStreamableHTTPTransport) -> None:
    relay._initialized = False
    if relay._client is not None:
        await relay._client.aclose()
        relay._client = None


async def _call_with_retry(
    relay: MCPStreamableHTTPTransport,
    tool: str,
    arguments: dict[str, Any],
    *,
    attempts: int = 3,
) -> Any:
    last_exc: Exception | None = None
    for attempt in range(attempts):
        try:
            return await relay.call_tool(tool, arguments)
        except (ToolCallError, httpx.HTTPError, OSError) as exc:
            last_exc = exc
            await _reset_transport(relay)
            if attempt + 1 < attempts:
                await asyncio.sleep(0.2 * (attempt + 1))
    assert last_exc is not None
    raise last_exc


async def run_relay_loop(settings: Settings | None = None) -> None:
    settings = settings or load_settings()
    if not settings.simhours_relay_url or not settings.simhours_relay_key:
        raise RuntimeError("Set SIMHOURS_RELAY_URL and SIMHOURS_RELAY_KEY to run relay mode.")

    tracer = CreditDeskTracer(settings)
    tracer.startup()
    operator = CreditDeskOperator(settings=settings, tracer=tracer)
    poll_relay, reply_relay = create_relay_transports(
        base_url=settings.simhours_relay_url,
        token=settings.simhours_relay_key,
        timeout_s=35.0,
    )
    seen_messages: dict[str, dict[str, Any]] = {}
    pending_replies: dict[str, dict[str, Any]] = {}

    async def _flush_pending_replies() -> None:
        for message_id, output in list(pending_replies.items()):
            try:
                await _call_with_retry(
                    reply_relay,
                    "endpoint_reply",
                    {"message_id": message_id, "output": output},
                    attempts=5,
                )
                pending_replies.pop(message_id, None)
                seen_messages[message_id] = output
                logger.info("Relay flushed pending reply for %s", message_id)
            except (ToolCallError, httpx.HTTPError, OSError) as exc:
                logger.warning("Relay pending reply still failing for %s (%s)", message_id, type(exc).__name__)

    async def dispatch(tool: str, args: dict[str, Any]) -> dict[str, Any]:
        payload = args if isinstance(args, dict) else {}
        if tool == "describe":
            return public_dump(operator.describe())
        if tool == "start_session":
            world = payload.get("world") if isinstance(payload.get("world"), dict) else {}
            logger.info(
                "Relay start_session keys=%s world_keys=%s",
                sorted(payload.keys()),
                sorted(world.keys()),
            )
            try:
                request = StartSessionRequest.model_validate(payload)
            except Exception:
                request = StartSessionRequest()
            logger.info(
                "Relay start_session resolved has_url=%s has_token=%s",
                bool(request.resolved_tool_base_url()),
                bool(request.resolved_token()),
            )
            return public_dump(await operator.start_session(request))
        if tool == "deliver":
            try:
                request = DeliverRequest.model_validate(payload)
            except Exception:
                request = DeliverRequest()
            return public_dump(await operator.deliver(request))
        if tool == "status":
            try:
                request = StatusRequest.model_validate(payload)
            except Exception:
                request = StatusRequest()
            return public_dump(operator.status(request))
        if tool == "stop":
            try:
                request = StopRequest.model_validate(payload)
            except Exception:
                request = StopRequest()
            return public_dump(await operator.stop(request))
        raise ValueError(f"Unsupported tool: {tool}")

    deliver_lock = asyncio.Lock()
    inflight_ids: set[str] = set()
    inflight_tasks: set[asyncio.Task[Any]] = set()

    async def handle_item(item: dict[str, Any]) -> None:
        message_id = item["message_id"]
        kind = item.get("kind")
        tool_name = item.get("tool", "describe")
        # Health/describe have a 5 s deadline; skip the extra ack round-trip.
        if kind != "health" and tool_name != "describe":
            try:
                await reply_relay.call_tool("endpoint_inbox_ack", {"message_id": message_id})
            except (ToolCallError, httpx.HTTPError, OSError):
                logger.warning("Relay ack failed for %s; answering anyway", message_id)

        output: dict[str, Any] | None = None
        try:
            if kind in {"call", "health"}:
                if tool_name == "deliver":
                    async with deliver_lock:
                        output = await dispatch(tool_name, item.get("args") or {})
                else:
                    output = await dispatch(tool_name, item.get("args") or {})
            elif kind == "webhook":
                output = {}
            else:
                output = {"status": 200, "body": public_dump(operator.describe())}
            if kind == "health" or tool_name == "describe":
                logger.info(
                    "Relay %s %s reply %s",
                    kind,
                    tool_name,
                    json.dumps(output, sort_keys=True),
                )
            seen_messages[message_id] = output
            reply = await _call_with_retry(
                reply_relay,
                "endpoint_reply",
                {"message_id": message_id, "output": output},
                attempts=5,
            )
            pending_replies.pop(message_id, None)
            status = reply.get("status") if isinstance(reply, dict) else None
            logger.info("Relay %s %s endpoint_reply status=%s", kind, tool_name, status)
        except Exception as exc:
            logger.exception("Relay item %s failed", message_id)
            # A computed answer must not be replaced by a tool error if the reply hop failed.
            if output is not None:
                pending_replies[message_id] = output
                return
            try:
                await _call_with_retry(
                    reply_relay,
                    "endpoint_reply",
                    {
                        "message_id": message_id,
                        "error": {"code": "operator_error", "message": type(exc).__name__},
                    },
                )
            except Exception:
                logger.warning("Relay error reply failed for %s", message_id)
        finally:
            inflight_ids.discard(message_id)

    logger.info("Starting Sim Hours relay loop against %s", settings.simhours_relay_url)
    try:
        while True:
            try:
                await _flush_pending_replies()
                poll = await poll_relay.call_tool("endpoint_inbox_next", {"wait_s": 20})
                item = poll.get("item") if isinstance(poll, dict) else None
                if not item:
                    continue

                message_id = item["message_id"]
                if message_id in inflight_ids:
                    continue
                if message_id in pending_replies:
                    continue
                if message_id in seen_messages:
                    await _call_with_retry(
                        reply_relay,
                        "endpoint_reply",
                        {"message_id": message_id, "output": seen_messages[message_id]},
                    )
                    continue

                inflight_ids.add(message_id)
                task = asyncio.create_task(handle_item(item))
                inflight_tasks.add(task)
                task.add_done_callback(inflight_tasks.discard)
            except (ToolCallError, httpx.HTTPError, OSError) as exc:
                logger.warning("Relay connection failed (%s); retrying", type(exc).__name__)
                await _reset_transport(poll_relay)
                await asyncio.sleep(1)
    finally:
        for task in list(inflight_tasks):
            task.cancel()
        if poll_relay._client is not None:
            await poll_relay._client.aclose()
        if reply_relay._client is not None:
            await reply_relay._client.aclose()
        tracer.shutdown()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(run_relay_loop())
