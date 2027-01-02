"""FastAPI HTTP & MCP Streamable HTTP entrypoint for `operator@1.1.0`.

Exposes:
- `GET /health` for local health probes
- `POST /mcp` and `POST /` implementing Sim Hours' MCP Streamable HTTP protocol
  (`initialize`, `notifications/initialized`, `tools/list`, `tools/call`) with
  Standard Webhooks v1 HMAC verification and `webhook-id` deduplication
- Direct JSON endpoints (`POST /describe`, `/start_session`, `/deliver`, `/status`, `/stop`)
"""

from __future__ import annotations

import json
import logging
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse

from credit_desk.config import Settings, load_settings
from credit_desk.models import (
    DeliverRequest,
    StartSessionRequest,
    StatusRequest,
    StopRequest,
)
from credit_desk.operator import CreditDeskOperator, SessionNotFoundError, TransportFactory, public_dump
from credit_desk.signing import SignatureVerificationError, verify_standard_webhook
from credit_desk.tracing import CreditDeskTracer

logger = logging.getLogger(__name__)

MCP_PROTOCOL_VERSION = "2025-03-26"

OPERATOR_TOOL_DEFINITIONS: list[dict[str, Any]] = [
    {
        "name": "describe",
        "description": "Return operator@1.1.0 metadata and health status.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": True},
    },
    {
        "name": "start_session",
        "description": "Initialize a Credit Desk session with tool endpoint, bearer token, and run mode.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": True},
    },
    {
        "name": "deliver",
        "description": "Process one weekly or final valuation tick idempotently with deterministic guardrails.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": True},
    },
    {
        "name": "status",
        "description": "Return compact status and exposure summary for an active or stopped session.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": True},
    },
    {
        "name": "stop",
        "description": "Stop a session, persist redacted summary under runs/, and flush Langfuse traces.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": True},
    },
]


def create_app(
    *,
    settings: Settings | None = None,
    transport_factory: TransportFactory | None = None,
    tracer: CreditDeskTracer | None = None,
    allow_funds_capping: bool = True,
) -> FastAPI:
    resolved_settings = settings or load_settings()
    resolved_tracer = tracer or CreditDeskTracer(resolved_settings)
    operator = CreditDeskOperator(
        settings=resolved_settings,
        tracer=resolved_tracer,
        transport_factory=transport_factory,
        allow_funds_capping=allow_funds_capping,
    )
    webhook_cache: dict[str, dict[str, Any]] = {}

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        resolved_tracer.startup()
        try:
            yield
        finally:
            resolved_tracer.shutdown()

    app = FastAPI(
        title="Debre Selam Bank Credit Desk Operator",
        version=resolved_settings.operator_version,
        lifespan=lifespan,
    )
    app.state.operator = operator
    app.state.settings = resolved_settings
    app.state.tracer = resolved_tracer

    def _verify_webhook_if_configured(request: Request, raw_body: bytes) -> str | None:
        webhook_id = request.headers.get("webhook-id")
        if resolved_settings.webhook_signing_secret:
            try:
                verify_standard_webhook(
                    secret=resolved_settings.webhook_signing_secret,
                    webhook_id=webhook_id,
                    webhook_timestamp=request.headers.get("webhook-timestamp"),
                    webhook_signature=request.headers.get("webhook-signature"),
                    raw_body=raw_body,
                )
            except SignatureVerificationError as exc:
                raise HTTPException(status_code=401, detail=str(exc)) from exc
        return webhook_id

    async def _dispatch_tool(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        if name == "describe":
            return public_dump(operator.describe())
        if name == "start_session":
            req = StartSessionRequest.model_validate(arguments or {})
            return public_dump(await operator.start_session(req))
        if name == "deliver":
            req = DeliverRequest.model_validate(arguments or {})
            return public_dump(await operator.deliver(req))
        if name == "status":
            req = StatusRequest.model_validate(arguments or {})
            return public_dump(operator.status(req))
        if name == "stop":
            req = StopRequest.model_validate(arguments or {})
            return public_dump(await operator.stop(req))
        raise ValueError(f"Unknown operator@1.1.0 tool: {name}")

    async def _handle_mcp_jsonrpc(request: Request) -> Response:
        raw_body = await request.body()
        webhook_id = _verify_webhook_if_configured(request, raw_body)

        if webhook_id and webhook_id in webhook_cache:
            return JSONResponse(content=webhook_cache[webhook_id])

        try:
            body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
        except json.JSONDecodeError as exc:
            raise HTTPException(status_code=400, detail="Invalid JSON body") from exc

        req_id = body.get("id")
        method = body.get("method", "")
        params = body.get("params") or {}

        if method == "initialize":
            result = {
                "protocolVersion": MCP_PROTOCOL_VERSION,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {
                    "name": resolved_settings.operator_name,
                    "version": resolved_settings.operator_version,
                },
            }
            payload = {"jsonrpc": "2.0", "id": req_id, "result": result}
            if webhook_id:
                webhook_cache[webhook_id] = payload
            return JSONResponse(content=payload)

        if method == "notifications/initialized":
            return Response(status_code=202)

        if method == "tools/list":
            payload = {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"tools": OPERATOR_TOOL_DEFINITIONS},
            }
            if webhook_id:
                webhook_cache[webhook_id] = payload
            return JSONResponse(content=payload)

        if method == "tools/call":
            tool_name = str(params.get("name", ""))
            tool_args = params.get("arguments") or {}
            try:
                output = await _dispatch_tool(tool_name, tool_args)
                payload = {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": json.dumps(output)}],
                        "structuredContent": output,
                        "isError": False,
                    },
                }
            except SessionNotFoundError as exc:
                payload = {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": json.dumps({"error": str(exc)})}],
                        "isError": True,
                    },
                }
            except Exception as exc:
                payload = {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32602, "message": str(exc)},
                }
            if webhook_id:
                webhook_cache[webhook_id] = payload
            return JSONResponse(content=payload)

        return JSONResponse(
            status_code=200,
            content={
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32601, "message": f"Method not found: {method}"},
            },
        )

    @app.get("/health")
    async def health() -> dict[str, Any]:
        desc = public_dump(operator.describe())
        desc["langfuse_enabled"] = resolved_tracer.enabled
        return desc

    @app.post("/")
    @app.post("/mcp")
    async def mcp_endpoint(request: Request) -> Response:
        return await _handle_mcp_jsonrpc(request)

    @app.post("/describe")
    @app.get("/describe")
    async def describe_route(request: Request) -> JSONResponse:
        raw_body = await request.body()
        if request.method == "POST":
            _verify_webhook_if_configured(request, raw_body)
        return JSONResponse(content=public_dump(operator.describe()))

    @app.post("/start_session")
    async def start_session_route(request: Request) -> JSONResponse:
        raw_body = await request.body()
        webhook_id = _verify_webhook_if_configured(request, raw_body)
        if webhook_id and webhook_id in webhook_cache:
            return JSONResponse(content=webhook_cache[webhook_id])
        payload_in = json.loads(raw_body.decode("utf-8")) if raw_body else {}
        out = public_dump(await operator.start_session(StartSessionRequest.model_validate(payload_in)))
        if webhook_id:
            webhook_cache[webhook_id] = out
        return JSONResponse(content=out)

    @app.post("/deliver")
    async def deliver_route(request: Request) -> JSONResponse:
        raw_body = await request.body()
        webhook_id = _verify_webhook_if_configured(request, raw_body)
        if webhook_id and webhook_id in webhook_cache:
            return JSONResponse(content=webhook_cache[webhook_id])
        payload_in = json.loads(raw_body.decode("utf-8")) if raw_body else {}
        try:
            out = public_dump(await operator.deliver(DeliverRequest.model_validate(payload_in)))
        except SessionNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        if webhook_id:
            webhook_cache[webhook_id] = out
        return JSONResponse(content=out)

    @app.post("/status")
    async def status_route(request: Request) -> JSONResponse:
        raw_body = await request.body()
        _verify_webhook_if_configured(request, raw_body)
        payload_in = json.loads(raw_body.decode("utf-8")) if raw_body else {}
        try:
            out = public_dump(operator.status(StatusRequest.model_validate(payload_in)))
        except SessionNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return JSONResponse(content=out)

    @app.post("/stop")
    async def stop_route(request: Request) -> JSONResponse:
        raw_body = await request.body()
        webhook_id = _verify_webhook_if_configured(request, raw_body)
        if webhook_id and webhook_id in webhook_cache:
            return JSONResponse(content=webhook_cache[webhook_id])
        payload_in = json.loads(raw_body.decode("utf-8")) if raw_body else {}
        try:
            out = public_dump(await operator.stop(StopRequest.model_validate(payload_in)))
        except SessionNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        if webhook_id:
            webhook_cache[webhook_id] = out
        return JSONResponse(content=out)

    return app


app = create_app()
