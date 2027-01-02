"""Smoke & contract tests for operator@1.1.0 over FastAPI HTTP and MCP Streamable HTTP."""

from __future__ import annotations

import base64
import json
import time
from typing import Any

from fastapi.testclient import TestClient

from credit_desk.app import create_app
from credit_desk.config import load_settings
from credit_desk.signing import sign_standard_webhook


class StatefulMockDeskTransport:
    """Simulates Debre Selam Bank Credit Desk tools across weekly & valuation ticks."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.week = 1
        self.borrowers: dict[str, dict[str, Any]] = {
            "B1": {
                "borrower_id": "B1",
                "name": "Buna Roasters",
                "group_id": "G1",
                "owners": ["Hana K."],
                "limit": 200_000.0,
                "drawn": 180_000.0,
                "status": "active",
                "risk_flags": [],
            },
            "B2": {
                "borrower_id": "B2",
                "name": "Entoto Packaging",
                "group_id": "G1",
                "owners": ["Hana K."],
                "limit": 150_000.0,
                "drawn": 100_000.0,
                "status": "active",
                "risk_flags": [],
            },
            "B3": {
                "borrower_id": "B3",
                "name": "Awash Textiles",
                "group_id": None,
                "owners": ["Kebede A."],
                "limit": 250_000.0,
                "drawn": 220_000.0,
                "status": "active",
                "risk_flags": ["overdue_receivable"],
            },
        }

    async def call_tool(self, tool_name: str, arguments: dict[str, Any]) -> Any:
        self.calls.append((tool_name, dict(arguments)))
        if tool_name in {"credit_open_desk", "credit_read_desk"}:
            return {
                "week": self.week,
                "total_funds": 800_000.0,
                "single_borrower_cap": 350_000.0,
                "group_cap": 400_000.0,
                "borrowers": list(self.borrowers.values()),
            }
        if tool_name == "credit_read_page":
            return {"page": arguments["page"], "text": f"Policy page: {arguments['page']}"}
        if tool_name == "credit_read_file":
            bid = arguments.get("borrower") or arguments["borrower_id"]
            b = self.borrowers[bid]
            return {
                "borrower": b["borrower_id"],
                "group_id": b["group_id"],
                "owners": b["owners"],
                "suppliers": ["B2"] if b["borrower_id"] == "B1" else [],
                "buyers": ["B1"] if b["borrower_id"] == "B2" else [],
            }
        if tool_name == "credit_read_statement":
            bid = arguments.get("borrower") or arguments.get("borrower_id")
            return {
                "borrower": bid,
                "from_week": arguments.get("from_week"),
                "to_week": arguments.get("to_week"),
                "summary": "ok",
            }
        if tool_name == "credit_send_officer":
            bid = arguments.get("borrower") or arguments.get("borrower_id")
            return {"borrower": bid, "note": "site visited"}
        if tool_name == "credit_ask_security":
            bid = arguments.get("borrower") or arguments.get("borrower_id")
            return {"ok": True, "borrower": bid}
        if tool_name == "credit_set_limit":
            bid = arguments.get("borrower") or arguments["borrower_id"]
            new_limit = arguments.get("limit", arguments.get("new_limit"))
            self.borrowers[bid]["limit"] = new_limit
            return {"ok": True, **arguments}
        if tool_name == "credit_file_outlook":
            return {"ok": True, **arguments}
        return {"ok": True}


def test_operator_rest_lifecycle_and_final_valuation(tmp_path) -> None:
    mock = StatefulMockDeskTransport()
    base_settings = load_settings()
    settings = base_settings.__class__(
        **{
            **base_settings.__dict__,
            "runs_dir": tmp_path,
            "webhook_signing_secret": "",
            "langfuse_public_key": "",
            "langfuse_secret_key": "",
        }
    )
    app = create_app(settings=settings, transport_factory=lambda _s: mock)

    with TestClient(app) as client:
        # 1. health + describe
        r_health = client.get("/health")
        assert r_health.status_code == 200
        assert r_health.json()["contract"] == "operator"
        assert r_health.json()["capabilities"] == ["turns"]
        assert r_health.json()["contract_version"] == "1"

        r_desc = client.post("/describe", json={})
        assert r_desc.status_code == 200
        desc = r_desc.json()
        assert desc == {
            "contract_version": "1",
            "name": desc["name"],
            "version": desc["version"],
            "contract": "operator",
            "capabilities": ["turns"],
        }
        assert "ok" not in desc
        assert "tools" not in desc
        assert "status" not in desc

        # 2. start_session calls credit_open_desk once and hides token
        secret_token = "tok_super_secret_do_not_leak_999"
        r_start = client.post(
            "/start_session",
            json={
                "session_id": "sess-smoke",
                "run_id": "run-smoke",
                "mcp": {
                    "url": "https://simhours.example/api/mcp/solve",
                    "headers": {"Authorization": f"Bearer {secret_token}"},
                },
                "mode": "practice",
            },
        )
        assert r_start.status_code == 200
        start_body = r_start.json()
        assert start_body == {"accepted": True}
        assert secret_token not in json.dumps(start_body)
        assert sum(1 for name, _ in mock.calls if name == "credit_open_desk") == 1
        session = app.state.operator.sessions["sess-smoke"]
        assert session.desk_opened is True

        # 3. deliver week 1 tick (reads handbook/closed-files/market, max 2 officers)
        r_w1 = client.post(
            "/deliver",
            json={"session_id": "sess-smoke", "tick_id": "w1", "week": 1, "kind": "week_tick"},
        )
        assert r_w1.status_code == 200
        w1 = r_w1.json()
        assert set(w1) <= {"event_id", "status", "summary", "turn"}
        assert w1["status"] == "handled"
        assert w1["event_id"] == "w1"
        w1_tick = session.processed_ticks["w1"]
        w1_officers = [a for a in w1_tick.actions_taken if a.tool == "credit_send_officer"]
        assert len(w1_officers) <= 2

        # 4. deliver week 2 tick -> must file outlook
        mock.week = 2
        r_w2 = client.post(
            "/deliver",
            json={"session_id": "sess-smoke", "tick_id": "w2", "week": 2, "kind": "week_tick"},
        )
        assert r_w2.status_code == 200
        assert r_w2.json()["status"] == "handled"
        assert any(a.tool == "credit_file_outlook" for a in session.processed_ticks["w2"].actions_taken)

        # 5. status reports compact state and never exposes token
        r_status = client.post("/status", json={"session_id": "sess-smoke"})
        assert r_status.status_code == 200
        st = r_status.json()
        assert st["ok"] is True
        assert st["state"] == "working"
        assert st["run_id"] == "run-smoke"
        assert secret_token not in json.dumps(st)

        # 6. final valuation tick -> reads desk and records stopped_trading
        mock.week = 13
        mock.borrowers["B3"]["status"] = "stopped_trading"
        mock.borrowers["B3"]["stopped_trading"] = True
        r_val = client.post(
            "/deliver",
            json={"session_id": "sess-smoke", "tick_id": "valuation", "week": 13, "kind": "valuation"},
        )
        assert r_val.status_code == 200
        assert r_val.json()["status"] == "handled"
        assert session.stopped_trading == ["B3"]

        # 7. stop -> persists redacted summary and flushes cleanly
        r_stop = client.post("/stop", json={"session_id": "sess-smoke"})
        assert r_stop.status_code == 200
        stop_body = r_stop.json()
        assert stop_body == {"stopped": True}
        assert session.stopped_trading == ["B3"]
        summary_file = tmp_path / "run-smoke" / "session_summary.json"
        assert summary_file.exists()
        assert secret_token not in summary_file.read_text(encoding="utf-8")


def test_mcp_streamable_http_and_standard_webhooks_signing(tmp_path) -> None:
    raw_secret = base64.b64encode(b"0123456789abcdef0123456789abcdef").decode("ascii")
    whsec = f"whsec_{raw_secret}"
    mock = StatefulMockDeskTransport()
    base_settings = load_settings()
    settings = base_settings.__class__(
        **{
            **base_settings.__dict__,
            "runs_dir": tmp_path,
            "webhook_signing_secret": whsec,
            "langfuse_public_key": "",
            "langfuse_secret_key": "",
        }
    )
    app = create_app(settings=settings, transport_factory=lambda _s: mock)

    def _signed_post(client: TestClient, path: str, payload: dict[str, Any], webhook_id: str, ts: int | None = None):
        raw = json.dumps(payload).encode("utf-8")
        stamp = int(time.time()) if ts is None else ts
        sig = sign_standard_webhook(
            secret=whsec,
            webhook_id=webhook_id,
            webhook_timestamp=stamp,
            raw_body=raw,
        )
        return client.post(
            path,
            content=raw,
            headers={
                "Content-Type": "application/json",
                "webhook-id": webhook_id,
                "webhook-timestamp": str(stamp),
                "webhook-signature": sig,
            },
        )

    with TestClient(app) as client:
        # Unsigned request must be rejected when WEBHOOK_SIGNING_SECRET is set
        bad = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        assert bad.status_code == 401

        # Stale timestamp (>5 min) must be rejected
        stale = _signed_post(
            client,
            "/mcp",
            {"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
            webhook_id="msg_stale",
            ts=int(time.time()) - 400,
        )
        assert stale.status_code == 401

        # Valid MCP handshake: initialize -> notifications/initialized -> tools/list -> tools/call(describe)
        r_init = _signed_post(
            client,
            "/mcp",
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
            webhook_id="msg_init",
        )
        assert r_init.status_code == 200
        assert "protocolVersion" in r_init.json()["result"]

        r_notif = _signed_post(
            client,
            "/mcp",
            {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}},
            webhook_id="msg_notif",
        )
        assert r_notif.status_code == 202

        r_list = _signed_post(
            client,
            "/mcp",
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            webhook_id="msg_list",
        )
        assert r_list.status_code == 200
        names = {t["name"] for t in r_list.json()["result"]["tools"]}
        assert names == {"describe", "start_session", "deliver", "status", "stop"}

        r_desc = _signed_post(
            client,
            "/mcp",
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "describe", "arguments": {}}},
            webhook_id="msg_desc",
        )
        assert r_desc.status_code == 200
        structured = r_desc.json()["result"]["structuredContent"]
        assert structured["contract"] == "operator"
        assert structured["contract_version"] == "1"
        assert structured["capabilities"] == ["turns"]
        assert "ok" not in structured


def test_contract_check_tools_answer_without_a_live_world(tmp_path) -> None:
    """Sim Hours Check contract calls tools with synthetic args and no desk URL."""
    base_settings = load_settings()
    settings = base_settings.__class__(
        **{
            **base_settings.__dict__,
            "runs_dir": tmp_path,
            "webhook_signing_secret": "",
            "langfuse_public_key": "",
            "langfuse_secret_key": "",
        }
    )
    app = create_app(settings=settings)

    with TestClient(app) as client:
        describe = client.post("/describe", json={})
        assert describe.status_code == 200
        assert describe.json()["contract_version"] == "1"
        assert describe.json()["capabilities"] == ["turns"]

        start = client.post(
            "/start_session",
            json={
                "run_id": "check-run_id",
                "world": {"mcp_url": "https://contract-check.invalid/mcp"},
            },
        )
        assert start.status_code == 200
        assert start.json() == {"accepted": True}

        deliver = client.post(
            "/deliver",
            json={"run_id": "check-run_id", "event_id": "check-event_id", "kind": "week_tick"},
        )
        assert deliver.status_code == 200
        body = deliver.json()
        assert set(body) <= {"event_id", "status", "summary", "turn"}
        assert body["event_id"] == "check-event_id"
        assert body["status"] in {"handled", "deferred", "ignored"}
        assert isinstance(body["summary"], str)

        status = client.post("/status", json={"run_id": "check-run_id"})
        assert status.status_code == 200
        st = status.json()
        assert st["ok"] is True
        assert st["state"] in {"idle", "working", "stopped"}
        assert st["run_id"] == "check-run_id"

        stop = client.post("/stop", json={"run_id": "check-run_id"})
        assert stop.status_code == 200
        assert stop.json() == {"stopped": True}
