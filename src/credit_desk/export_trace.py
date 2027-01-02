"""Export a completed Credit Desk run trace from Langfuse SDK v5 into `runs/<run_id>/`.

Uses ONLY Langfuse Python SDK v5 APIs:
- `client.create_trace_id(seed=run_id)`
- `client.api.observations.get_many(trace_id=..., fields="basic,io")` following `meta.cursor`
- `client.api.scores.get_many(..., fields="subject")`
- `client.get_trace_url(trace_id=...)`

Accounts for the 15-30s Langfuse ingestion lag via configurable wait/polling.

Usage:
    python -m credit_desk.export_trace <run_id> [--wait-seconds 20] [--poll-interval 5]
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path
from typing import Any

from credit_desk.config import Settings, load_settings
from credit_desk.tracing import mask_otel_spans, redact_data


def _serialize_item(obj: Any) -> dict[str, Any]:
    if hasattr(obj, "model_dump"):
        return redact_data(obj.model_dump(mode="json"))
    if hasattr(obj, "dict"):
        return redact_data(obj.dict())
    if isinstance(obj, dict):
        return redact_data(obj)
    return {"value": str(obj)}


def fetch_observations(client: Any, *, trace_id: str, limit: int = 100) -> list[dict[str, Any]]:
    """Paginate `api.observations.get_many(trace_id=..., fields='basic,io')` via `meta.cursor`."""
    observations: list[dict[str, Any]] = []
    cursor: str | None = None
    while True:
        kwargs: dict[str, Any] = {
            "trace_id": trace_id,
            "fields": "basic,io",
            "limit": limit,
        }
        if cursor:
            kwargs["cursor"] = cursor
        resp = client.api.observations.get_many(**kwargs)
        data = getattr(resp, "data", None) or []
        observations.extend(_serialize_item(item) for item in data)
        meta = getattr(resp, "meta", None)
        cursor = getattr(meta, "cursor", None) if meta is not None else None
        if not cursor:
            break
    return observations


def fetch_scores(client: Any, *, trace_id: str, limit: int = 100) -> list[dict[str, Any]]:
    """Fetch trace/observation scores via `api.scores.get_many(..., fields='subject')` following `meta.cursor`."""
    scores: list[dict[str, Any]] = []
    cursor: str | None = None
    while True:
        kwargs: dict[str, Any] = {
            "trace_id": trace_id,
            "fields": "subject",
            "limit": limit,
        }
        if cursor:
            kwargs["cursor"] = cursor
        resp = client.api.scores.get_many(**kwargs)
        data = getattr(resp, "data", None) or []
        scores.extend(_serialize_item(item) for item in data)
        meta = getattr(resp, "meta", None)
        cursor = getattr(meta, "cursor", None) if meta is not None else None
        if not cursor:
            break
    return scores


def export_run_trace(
    *,
    run_id: str,
    trace_id: str | None = None,
    wait_seconds: int = 20,
    poll_interval: int = 5,
    settings: Settings | None = None,
    client: Any | None = None,
) -> dict[str, Any]:
    """Export observations, scores, trace_id, and trace_url to `runs/<run_id>/`."""
    cfg = settings or load_settings()
    if client is None:
        if not cfg.langfuse_configured:
            raise RuntimeError("LANGFUSE_PUBLIC_KEY and LANGFUSE_SECRET_KEY must be set to export traces.")
        from langfuse import Langfuse

        client = Langfuse(
            public_key=cfg.langfuse_public_key,
            secret_key=cfg.langfuse_secret_key,
            base_url=cfg.langfuse_base_url,
            mask_otel_spans=mask_otel_spans,
        )

    resolved_trace_id = trace_id or str(client.create_trace_id(seed=run_id))
    deadline = time.monotonic() + max(0, wait_seconds)
    observations: list[dict[str, Any]] = []
    while True:
        observations = fetch_observations(client, trace_id=resolved_trace_id)
        if observations or time.monotonic() >= deadline:
            break
        time.sleep(min(poll_interval, max(0.1, deadline - time.monotonic())))

    scores = fetch_scores(client, trace_id=resolved_trace_id)
    try:
        trace_url = client.get_trace_url(trace_id=resolved_trace_id)
    except Exception:
        trace_url = None

    decisions = [
        {
            "id": obs.get("id"),
            "name": obs.get("name"),
            "type": obs.get("type"),
            "start_time": obs.get("start_time") or obs.get("startTime"),
            "input": obs.get("input"),
            "output": obs.get("output"),
        }
        for obs in observations
        if obs.get("type") in {"TOOL", "GUARDRAIL", "GENERATION", "SPAN", "tool", "guardrail", "generation", "span"}
    ]

    export_doc = {
        "run_id": run_id,
        "trace_id": resolved_trace_id,
        "trace_url": trace_url,
        "observation_count": len(observations),
        "score_count": len(scores),
        "decisions": decisions,
        "scores": scores,
    }

    out_dir = cfg.runs_dir / run_id
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / "trace_export.json"
    json_path.write_text(json.dumps(export_doc, indent=2), encoding="utf-8")

    md_lines = [
        f"# Run Trace Export — `{run_id}`",
        "",
        f"- **Trace ID:** `{resolved_trace_id}`",
        f"- **Trace URL:** {trace_url or 'N/A'}",
        f"- **Observations:** {len(observations)}",
        f"- **Scores:** {len(scores)}",
        "",
        "## Decision Records",
        "",
    ]
    for idx, dec in enumerate(decisions, start=1):
        md_lines.append(f"{idx}. **{dec.get('name')}** (`{dec.get('type')}`)")
    if scores:
        md_lines.extend(["", "## Scores", ""])
        for sc in scores:
            md_lines.append(f"- `{sc.get('name')}` = `{sc.get('value')}` ({sc.get('comment') or ''})")
    md_path = out_dir / "decisions.md"
    md_path.write_text("\n".join(md_lines) + "\n", encoding="utf-8")

    return {
        **export_doc,
        "json_path": str(json_path),
        "markdown_path": str(md_path),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Export a Langfuse SDK v5 trace for a Credit Desk run.")
    parser.add_argument("run_id", help="Run ID (used as deterministic trace seed)")
    parser.add_argument("--trace-id", default=None, help="Optional explicit trace_id override")
    parser.add_argument("--wait-seconds", type=int, default=20, help="Seconds to poll for Langfuse ingestion lag")
    parser.add_argument("--poll-interval", type=int, default=5, help="Polling interval in seconds")
    args = parser.parse_args()

    result = export_run_trace(
        run_id=args.run_id,
        trace_id=args.trace_id,
        wait_seconds=args.wait_seconds,
        poll_interval=args.poll_interval,
    )
    print(
        json.dumps(
            {
                "run_id": result["run_id"],
                "trace_id": result["trace_id"],
                "trace_url": result["trace_url"],
                "observation_count": result["observation_count"],
                "score_count": result["score_count"],
                "json_path": result["json_path"],
                "markdown_path": result["markdown_path"],
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
