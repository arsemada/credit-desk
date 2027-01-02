"""Persist redacted Credit Desk run artifacts under `runs/<run_id>/`."""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any

from credit_desk.models import utc_now_iso
from credit_desk.tracing import redact_data, redact_text

logger = logging.getLogger(__name__)

_SAFE_RUN_ID = re.compile(r"[^A-Za-z0-9._-]+")


def safe_run_id(run_id: str) -> str:
    cleaned = _SAFE_RUN_ID.sub("_", str(run_id or "local-run")).strip("._")
    return (cleaned or "local-run")[:120]


def raw_page_text(raw: Any) -> str:
    """Return the full page text without compacting it."""
    if isinstance(raw, dict):
        data = raw.get("data")
        if isinstance(data, dict) and data.get("response") is not None:
            raw = data["response"]
        elif raw.get("response") is not None:
            raw = raw["response"]
    if isinstance(raw, str):
        return raw
    if isinstance(raw, dict):
        for key in ("text", "content", "body", "markdown", "page_text"):
            val = raw.get(key)
            if isinstance(val, str) and val.strip():
                extra = {k: v for k, v in raw.items() if k not in {key, "page"}}
                if extra:
                    return val + "\n\n" + json.dumps(extra, indent=2, ensure_ascii=False)
                return val
        return json.dumps(raw, indent=2, ensure_ascii=False)
    return str(raw)


class RunLogger:
    """Writes handbook/closed-files/market pages and redacted tool logs for one run."""

    def __init__(self, runs_dir: Path, run_id: str) -> None:
        self.run_id = run_id
        self.root = Path(runs_dir) / safe_run_id(run_id)
        self.pages_dir = self.root / "pages"
        self.tool_log_path = self.root / "tool_log.jsonl"
        self.weekly_log_path = self.root / "weekly_log.jsonl"

    def _ensure(self) -> None:
        self.pages_dir.mkdir(parents=True, exist_ok=True)

    def save_page(self, name: str, raw: Any) -> Path | None:
        try:
            self._ensure()
            path = self.pages_dir / f"{name}.txt"
            path.write_text(raw_page_text(raw), encoding="utf-8")
            return path
        except Exception as exc:
            logger.warning("Failed to save page %s for %s: %s", name, self.run_id, type(exc).__name__)
            return None

    def log_tool(
        self,
        tool: str,
        arguments: dict[str, Any] | None,
        result: Any = None,
        *,
        error: str | None = None,
        ok: bool = True,
    ) -> None:
        try:
            self._ensure()
            record = {
                "ts": utc_now_iso(),
                "tool": tool,
                "arguments": redact_data(arguments or {}),
                "ok": ok,
                "error": redact_text(error) if error else None,
                "result": redact_data(result),
            }
            with self.tool_log_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
            logger.info(
                "desk tool %s ok=%s args=%s error=%s result=%s",
                tool,
                ok,
                json.dumps(record["arguments"], default=str)[:500],
                record["error"],
                json.dumps(record["result"], default=str)[:500] if result is not None else None,
            )
        except Exception as exc:
            logger.warning("Failed to log tool %s for %s: %s", tool, self.run_id, type(exc).__name__)

    def save_tool_schemas(self, schemas: dict[str, Any]) -> Path | None:
        """Persist desk `tools/list` input schemas with no tokens or secrets."""
        try:
            self._ensure()
            path = self.root / "desk_tool_schemas.json"
            path.write_text(
                json.dumps(redact_data(schemas), indent=2, ensure_ascii=False, default=str),
                encoding="utf-8",
            )
            return path
        except Exception as exc:
            logger.warning("Failed to save desk tool schemas for %s: %s", self.run_id, type(exc).__name__)
            return None

    def log_week(self, payload: dict[str, Any]) -> None:
        try:
            self._ensure()
            row = dict(payload)
            row.setdefault("ts", utc_now_iso())
            with self.weekly_log_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(redact_data(row), ensure_ascii=False, default=str) + "\n")
        except Exception as exc:
            logger.warning("Failed to write weekly log for %s: %s", self.run_id, type(exc).__name__)
