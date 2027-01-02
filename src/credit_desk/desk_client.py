"""Async client for calling Sim Hours Credit Desk tools over MCP Streamable HTTP or REST.

Supports an injectable `ToolTransport` for deterministic offline unit tests,
redacts bearer tokens from logs and Langfuse spans, and wraps every desk call
in a Langfuse SDK v5 `as_type="tool"` observation.
"""

from __future__ import annotations

import json
import logging
import math
from typing import Any, Protocol

import httpx

from credit_desk.run_log import RunLogger
from credit_desk.tracing import CreditDeskTracer, redact_data

logger = logging.getLogger(__name__)

STATEMENT_MAX_WEEKS = 8
DESK_READ_RETRY_ATTEMPTS = 3
DESK_READ_RETRY_DELAY_S = 0.75

# Assignment worked example: borrower "B04", limit 5400, reason "...".
# Live tools/list, when available, overrides these fallbacks.
DEFAULT_SET_LIMIT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "borrower": {"type": "string"},
        "limit": {"type": "integer"},
        "reason": {"type": "string"},
    },
    "required": ["borrower", "limit", "reason"],
    "additionalProperties": False,
}
DEFAULT_OUTLOOK_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "chances": {
            "type": "object",
            "additionalProperties": {"type": "integer", "minimum": 0, "maximum": 100},
        }
    },
    "required": ["chances"],
    "additionalProperties": False,
}
_REFUSAL_MARKERS = (
    "over_the_desk_funds",
    "refused",
    "rejected",
    "denied",
    "not_allowed",
    "invalid_argument",
    "missing_argument",
)


def statement_week_chunks(
    from_week: int,
    to_week: int,
    *,
    max_weeks: int = STATEMENT_MAX_WEEKS,
) -> list[tuple[int, int]]:
    """Split an inclusive week range into windows of at most `max_weeks`."""
    start = int(from_week)
    end = int(to_week)
    if start > end:
        start, end = end, start
    chunks: list[tuple[int, int]] = []
    cursor = start
    span = max(1, int(max_weeks))
    while cursor <= end:
        chunk_end = min(cursor + span - 1, end)
        chunks.append((cursor, chunk_end))
        cursor = chunk_end + 1
    return chunks


def as_limit_int(value: Any, *, floor: bool = False) -> int:
    """Coerce a desk limit to a strict Python int. Never return float."""
    number = float(value)
    if floor:
        return int(math.floor(number))
    return int(round(number))


def is_desk_not_open(payload: Any) -> bool:
    """True when a desk read says the books are not ready yet."""
    if payload is None:
        return False
    if isinstance(payload, str):
        return "desk_not_open" in payload.lower()
    if isinstance(payload, dict):
        blob = json.dumps(payload, default=str).lower()
        if "desk_not_open" in blob:
            return True
        nested = payload.get("error")
        if isinstance(nested, dict) and "desk_not_open" in json.dumps(nested, default=str).lower():
            return True
    return False


def schema_for_tool(tools: list[dict[str, Any]] | None, tool_name: str) -> dict[str, Any] | None:
    if not tools:
        return None
    for tool in tools:
        if not isinstance(tool, dict):
            continue
        if str(tool.get("name") or "") == tool_name:
            schema = tool.get("inputSchema") or tool.get("input_schema") or tool.get("parameters")
            return schema if isinstance(schema, dict) else None
    return None


def _schema_properties(schema: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(schema, dict):
        return {}
    props = schema.get("properties")
    return props if isinstance(props, dict) else {}


def _schema_required(schema: dict[str, Any] | None) -> list[str]:
    if not isinstance(schema, dict):
        return []
    required = schema.get("required")
    if isinstance(required, list):
        return [str(item) for item in required]
    return []


def build_set_limit_arguments(
    borrower_id: str,
    new_limit: Any,
    *,
    reason: str | None = None,
    schema: dict[str, Any] | None = None,
    floor: bool = False,
) -> dict[str, Any]:
    """Build `credit_set_limit` args from the live schema, with integer limits."""
    schema = schema or DEFAULT_SET_LIMIT_SCHEMA
    props = _schema_properties(schema)
    required = set(_schema_required(schema))
    additional = schema.get("additionalProperties", True)
    limit_value = as_limit_int(new_limit, floor=floor)
    borrower_key = "borrower"
    for candidate in ("borrower", "borrower_id", "id"):
        if candidate in props:
            borrower_key = candidate
            break
    limit_key = "limit" if "limit" in props or not props else next(
        (key for key in ("limit", "new_limit", "amount") if key in props),
        "limit",
    )
    args: dict[str, Any] = {borrower_key: borrower_id, limit_key: limit_value}
    reason_text = (reason or "").strip() or f"Set {borrower_id} limit to {limit_value}"
    if "reason" in props or "reason" in required or additional is not False:
        args["reason"] = reason_text
    elif "reason" in required:
        args["reason"] = reason_text
    if additional is False:
        allowed = set(props) | required
        args = {key: value for key, value in args.items() if key in allowed or not allowed}
    if "reason" in required and "reason" not in args:
        args["reason"] = reason_text
    args[limit_key] = int(args[limit_key])
    return args


def _outlook_value_schema(schema: dict[str, Any] | None, key: str) -> dict[str, Any]:
    props = _schema_properties(schema)
    spec = props.get(key)
    return spec if isinstance(spec, dict) else {}


def build_outlook_arguments(
    week: int,
    chances: dict[str, Any],
    *,
    schema: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build `credit_file_outlook` args from the live schema."""
    schema = schema or DEFAULT_OUTLOOK_SCHEMA
    props = _schema_properties(schema)
    required = _schema_required(schema)
    additional = schema.get("additionalProperties", True)
    percents = {str(bid): int(value) for bid, value in chances.items()}

    payload_key = None
    for candidate in ("chances", "probabilities", "outlook", "forecast"):
        if candidate in props or candidate in required:
            payload_key = candidate
            break
    if payload_key is None:
        payload_key = "chances" if not props else next(iter(props))

    value_schema = _outlook_value_schema(schema, payload_key)
    value_type = str(value_schema.get("type") or "object")
    if value_type == "array":
        item_schema = value_schema.get("items") if isinstance(value_schema.get("items"), dict) else {}
        item_props = item_schema.get("properties") if isinstance(item_schema.get("properties"), dict) else {}
        borrower_key = next((key for key in ("borrower", "borrower_id", "id") if key in item_props), "borrower")
        chance_key = next(
            (key for key in ("chance", "percent", "probability", "outlook") if key in item_props),
            "chance",
        )
        payload: Any = [{borrower_key: bid, chance_key: pct} for bid, pct in sorted(percents.items())]
    else:
        payload = percents

    args: dict[str, Any] = {payload_key: payload}
    if "week" in props or "week" in required:
        args["week"] = int(week)
    if additional is False and props:
        args = {key: value for key, value in args.items() if key in props or key in required}
    for key in required:
        if key not in args:
            if key == "week":
                args["week"] = int(week)
            elif key in {"chances", "probabilities", "outlook", "forecast"}:
                args[key] = payload
    return args


def unwrap_desk_payload(result: Any) -> Any:
    """Peel Sim Hours' `{ok, data: {response: ...}}` envelope when present."""
    if not isinstance(result, dict):
        return result
    data = result.get("data")
    if isinstance(data, dict) and "response" in data:
        response = data.get("response")
        if response is not None:
            return response
    if "response" in result and isinstance(result.get("response"), (dict, list, str)):
        return result["response"]
    return result


def interpret_tool_result(result: Any) -> tuple[bool, str]:
    """Return whether a desk tool result was applied, plus a short status/error."""
    if result is None:
        return True, "ok"
    if isinstance(result, str):
        low = result.lower()
        if any(marker in low for marker in _REFUSAL_MARKERS):
            return False, result[:300]
        return True, result[:300]
    if isinstance(result, dict):
        blob = json.dumps(result, default=str).lower()
        if "over_the_desk_funds" in blob:
            return False, "over_the_desk_funds"
        if result.get("ok") is False or result.get("success") is False or result.get("applied") is False:
            detail = result.get("error") or result.get("status") or result.get("reason") or "refused"
            return False, str(detail)
        nested = result.get("data")
        if isinstance(nested, dict) and nested.get("status") not in {None, "ok"}:
            return False, str(nested.get("status"))
        status = str(result.get("status") or result.get("outcome") or "").strip().lower()
        if status in {"refused", "rejected", "error", "failed", "denied", "over_the_desk_funds"}:
            return False, status
        if result.get("error"):
            return False, str(result.get("error"))
        if any(marker in blob for marker in ("\"refused\"", "invalid argument", "missing required", "invalid_args")):
            return False, str(result.get("status") or result.get("error") or "refused")
        return True, status or "ok"
    return True, "ok"


class ToolCallError(RuntimeError):
    """Raised when a remote Credit Desk tool call fails."""


class ToolTransport(Protocol):
    async def call_tool(self, tool_name: str, arguments: dict[str, Any]) -> Any: ...


class MCPStreamableHTTPTransport:
    """Calls Sim Hours world tools over MCP Streamable HTTP (JSON-RPC 2.0)."""

    def __init__(
        self,
        *,
        base_url: str,
        token: str,
        timeout_s: float = 30.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self._token = token
        self.timeout_s = timeout_s
        self._session_id: str | None = None
        self._initialized: bool = False
        self._req_id: int = 0
        self._client: httpx.AsyncClient | None = None

    async def _http(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(timeout=self.timeout_s)
        return self._client

    def _headers(self) -> dict[str, str]:
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": "2025-03-26",
        }
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        if self._session_id:
            headers["Mcp-Session-Id"] = self._session_id
        return headers

    def _next_id(self) -> int:
        self._req_id += 1
        return self._req_id

    @staticmethod
    def _parse_response(resp: httpx.Response) -> dict[str, Any]:
        ctype = resp.headers.get("content-type", "").lower()
        if "text/event-stream" in ctype:
            last_json: dict[str, Any] = {}
            for line in resp.text.splitlines():
                line = line.strip()
                if line.startswith("data:"):
                    payload = line[5:].strip()
                    if payload and payload != "[DONE]":
                        try:
                            last_json = json.loads(payload)
                        except json.JSONDecodeError:
                            pass
            return last_json
        if not resp.content:
            return {}
        return resp.json()

    async def _ensure_initialized(self, client: httpx.AsyncClient) -> None:
        if self._initialized:
            return
        init_body = {
            "jsonrpc": "2.0",
            "id": self._next_id(),
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "credit-desk-operator", "version": "0.1.0"},
            },
        }
        try:
            resp = await client.post(self.base_url, json=init_body, headers=self._headers())
        except (httpx.HTTPError, OSError) as exc:
            self._initialized = False
            if self._client is not None:
                await self._client.aclose()
                self._client = None
            raise ToolCallError(f"MCP initialize transport error: {type(exc).__name__}") from exc
        if resp.status_code >= 400:
            raise ToolCallError(f"MCP initialize failed with HTTP {resp.status_code}")
        sid = resp.headers.get("mcp-session-id") or resp.headers.get("Mcp-Session-Id")
        if sid:
            self._session_id = sid
        # Send notifications/initialized (best-effort)
        notif_body = {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}}
        try:
            await client.post(self.base_url, json=notif_body, headers=self._headers())
        except Exception:
            pass
        self._initialized = True

    async def call_tool(self, tool_name: str, arguments: dict[str, Any]) -> Any:
        if not self.base_url:
            raise ToolCallError("tool_base_url is empty")
        if not (self.base_url.startswith("http://") or self.base_url.startswith("https://")):
            raise ToolCallError("tool_base_url is missing an http:// or https:// protocol")

        client = await self._http()
        try:
            await self._ensure_initialized(client)
            body = {
                "jsonrpc": "2.0",
                "id": self._next_id(),
                "method": "tools/call",
                "params": {"name": tool_name, "arguments": arguments},
            }
            resp = await client.post(self.base_url, json=body, headers=self._headers())
        except (httpx.HTTPError, OSError) as exc:
            self._initialized = False
            if self._client is not None:
                await self._client.aclose()
                self._client = None
            raise ToolCallError(f"MCP tool '{tool_name}' transport error: {type(exc).__name__}") from exc
        if resp.status_code >= 400:
            raise ToolCallError(f"MCP tool '{tool_name}' failed with HTTP {resp.status_code}")
        data = self._parse_response(resp)

        if "error" in data and data["error"]:
            err = data["error"]
            raise ToolCallError(f"MCP tool '{tool_name}' error: {err.get('message', err)}")

        result = data.get("result", data)
        if isinstance(result, dict):
            if result.get("isError"):
                raise ToolCallError(f"Tool '{tool_name}' returned error: {result.get('content')}")
            if "structuredContent" in result and result["structuredContent"] is not None:
                return result["structuredContent"]
            content = result.get("content")
            if isinstance(content, list) and content:
                first = content[0]
                if isinstance(first, dict) and first.get("type") == "text" and isinstance(first.get("text"), str):
                    txt = first["text"].strip()
                    try:
                        return json.loads(txt)
                    except json.JSONDecodeError:
                        return {"text": txt}
        return result

    async def list_tools(self) -> list[dict[str, Any]]:
        """Return Sim Hours desk `tools/list` entries, including input schemas."""
        if not self.base_url:
            raise ToolCallError("tool_base_url is empty")
        client = await self._http()
        try:
            await self._ensure_initialized(client)
            body = {"jsonrpc": "2.0", "id": self._next_id(), "method": "tools/list", "params": {}}
            resp = await client.post(self.base_url, json=body, headers=self._headers())
        except (httpx.HTTPError, OSError) as exc:
            self._initialized = False
            if self._client is not None:
                await self._client.aclose()
                self._client = None
            raise ToolCallError(f"MCP tools/list transport error: {type(exc).__name__}") from exc
        if resp.status_code >= 400:
            raise ToolCallError(f"MCP tools/list failed with HTTP {resp.status_code}")
        data = self._parse_response(resp)
        if "error" in data and data["error"]:
            err = data["error"]
            raise ToolCallError(f"MCP tools/list error: {err.get('message', err)}")
        result = data.get("result", data)
        tools = result.get("tools") if isinstance(result, dict) else None
        return [tool for tool in tools if isinstance(tool, dict)] if isinstance(tools, list) else []


class RESTToolTransport:
    """Fallback transport posting directly to `<tool_base_url>/<tool_name>`."""

    def __init__(self, *, base_url: str, token: str, timeout_s: float = 30.0) -> None:
        self.base_url = base_url.rstrip("/")
        self._token = token
        self.timeout_s = timeout_s

    async def call_tool(self, tool_name: str, arguments: dict[str, Any]) -> Any:
        headers = {"Content-Type": "application/json"}
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        async with httpx.AsyncClient(timeout=self.timeout_s) as client:
            resp = await client.post(f"{self.base_url}/{tool_name}", json=arguments, headers=headers)
            if resp.status_code >= 400:
                raise ToolCallError(f"REST tool '{tool_name}' failed with HTTP {resp.status_code}")
            return resp.json() if resp.content else {}


class CreditDeskToolClient:
    """Typed client for all Debre Selam Bank Credit Desk simulation tools."""

    def __init__(
        self,
        transport: ToolTransport,
        *,
        tracer: CreditDeskTracer | None = None,
        run_logger: RunLogger | None = None,
    ) -> None:
        self.transport = transport
        self.tracer = tracer
        self.run_logger = run_logger
        self.tool_schemas: dict[str, dict[str, Any]] = {}

    async def load_tool_schemas(self) -> dict[str, dict[str, Any]]:
        """Fetch live MCP input schemas when the transport supports `tools/list`."""
        lister = getattr(self.transport, "list_tools", None)
        if lister is None:
            return dict(self.tool_schemas)
        try:
            tools = await lister()
        except Exception as exc:
            logger.warning("Desk tools/list failed: %s", type(exc).__name__)
            return dict(self.tool_schemas)
        schemas: dict[str, dict[str, Any]] = {}
        for tool in tools or []:
            if not isinstance(tool, dict):
                continue
            name = str(tool.get("name") or "")
            schema = tool.get("inputSchema") or tool.get("input_schema") or tool.get("parameters")
            if name and isinstance(schema, dict):
                schemas[name] = schema
        self.tool_schemas = schemas
        if self.run_logger is not None:
            self.run_logger.save_tool_schemas(schemas)
        return dict(self.tool_schemas)

    def _record(self, tool_name: str, args: dict[str, Any], result: Any, error: str | None, ok: bool) -> None:
        if self.run_logger is not None:
            self.run_logger.log_tool(tool_name, args, result, error=error, ok=ok)

    async def call(self, tool_name: str, arguments: dict[str, Any] | None = None) -> Any:
        args = arguments or {}
        try:
            if self.tracer is not None:
                with self.tracer.observation(
                    as_type="tool",
                    name=tool_name,
                    input_data=redact_data(args),
                ) as span:
                    result = await self.transport.call_tool(tool_name, args)
                    span.update(output=redact_data(result))
            else:
                result = await self.transport.call_tool(tool_name, args)
        except Exception as exc:
            self._record(tool_name, args, None, error=f"{type(exc).__name__}: {exc}", ok=False)
            raise
        ok, detail = interpret_tool_result(result)
        self._record(tool_name, args, result, error=None if ok else detail, ok=ok)
        if not ok:
            logger.warning("Desk tool %s refused or failed: %s", tool_name, detail)
        return unwrap_desk_payload(result)

    async def credit_open_desk(self) -> Any:
        return await self.call("credit_open_desk", {})

    async def credit_read_desk(self) -> Any:
        return await self.call("credit_read_desk", {})

    async def credit_read_file(self, borrower_id: str) -> Any:
        return await self.call("credit_read_file", {"borrower": borrower_id})

    async def credit_read_statement(
        self,
        borrower_id: str,
        from_week: int,
        to_week: int,
    ) -> Any:
        """Read a statement, splitting ranges longer than 8 weeks into chunks."""
        chunks = statement_week_chunks(from_week, to_week)
        results: list[Any] = []
        for chunk_from, chunk_to in chunks:
            results.append(
                await self.call(
                    "credit_read_statement",
                    {
                        "borrower": borrower_id,
                        "from_week": chunk_from,
                        "to_week": chunk_to,
                    },
                )
            )
        if len(results) == 1:
            return results[0]
        return {
            "borrower": borrower_id,
            "from_week": from_week,
            "to_week": to_week,
            "chunks": results,
        }

    async def credit_read_page(self, page: str) -> Any:
        return await self.call("credit_read_page", {"page": page})

    async def credit_send_officer(self, borrower_id: str, focus: str | None = None) -> Any:
        args: dict[str, Any] = {"borrower": borrower_id}
        return await self.call("credit_send_officer", args)

    async def credit_ask_security(
        self,
        borrower_id: str,
        *,
        reason: str | None = None,
        idempotency_key: str | None = None,
    ) -> Any:
        args: dict[str, Any] = {"borrower": borrower_id}
        if reason:
            args["reason"] = reason
        return await self.call("credit_ask_security", args)

    async def credit_set_limit(
        self,
        borrower_id: str,
        new_limit: float,
        *,
        reason: str | None = None,
        idempotency_key: str | None = None,
        floor: bool = False,
    ) -> Any:
        args = build_set_limit_arguments(
            borrower_id,
            new_limit,
            reason=reason,
            schema=self.tool_schemas.get("credit_set_limit"),
            floor=floor,
        )
        return await self.call("credit_set_limit", args)

    async def credit_file_outlook(
        self,
        week: int,
        outlook: dict[str, Any],
        *,
        idempotency_key: str | None = None,
    ) -> Any:
        chances = outlook.get("chances") if isinstance(outlook.get("chances"), dict) else outlook
        if not isinstance(chances, dict):
            chances = {}
        args = build_outlook_arguments(
            week,
            chances,
            schema=self.tool_schemas.get("credit_file_outlook"),
        )
        return await self.call("credit_file_outlook", args)
