"""Unit tests for Langfuse SDK v5 tracing safety, OTel masking, and trace export."""

from __future__ import annotations

import json
from types import SimpleNamespace

from credit_desk.config import load_settings
from credit_desk.export_trace import export_run_trace
from credit_desk.tracing import CreditDeskTracer, mask_otel_spans, redact_data, truncate_metadata


def test_tracer_disables_gracefully_without_keys() -> None:
    base = load_settings()
    settings = base.__class__(
        **{
            **base.__dict__,
            "langfuse_public_key": "",
            "langfuse_secret_key": "",
        }
    )
    tracer = CreditDeskTracer(settings)
    assert tracer.startup() is False
    assert tracer.enabled is False

    # Context managers & scoring must work cleanly as no-ops
    tid = tracer.create_run_trace_id("run-local-test")
    assert len(tid) == 32
    with tracer.run_span(run_id="run-local-test", name="test.run", mode="practice") as s:
        s.update(output={"ok": True})
        with tracer.observation(as_type="guardrail", name="guardrail.test") as g:
            g.update(output={"check_refused": True})
            tracer.score_check_refused(reason="over cap", guardrail="funds_cap")
    tracer.shutdown()


def test_mask_otel_spans_and_redaction_strip_secrets() -> None:
    dirty = {
        "Authorization": "Bearer super_secret_token_123456",
        "nested": {
            "token": "abc123secret",
            "note": "called with whsec_abcdefghijklmnop and sk-lf-1234567890abcdef",
        },
    }
    cleaned = redact_data(dirty)
    serialized = json.dumps(cleaned)
    assert "super_secret_token_123456" not in serialized
    assert "abc123secret" not in serialized
    assert "whsec_abcdefghijklmnop" not in serialized
    assert "sk-lf-1234567890abcdef" not in serialized

    # Verify mask_otel_spans produces OTel patches when langfuse.types is installed
    fake_span = SimpleNamespace(
        attributes={
            "http.request.header.authorization": "Bearer secret_header_token_987654",
            "langfuse.observation.input": '{"token": "my_secret_run_token"}',
            "langfuse.trace.metadata.raw_note": json.dumps("Bearer meta_secret_token_424242"),
            "langfuse.trace.metadata.auth_token": json.dumps("hidden_token_value"),
            "safe.attr": "ok",
        }
    )
    result = mask_otel_spans(params=SimpleNamespace(spans={"span-1": fake_span}))
    assert result is not None
    patch = result.span_patches["span-1"]
    assert "secret_header_token_987654" not in json.dumps(patch.set_attributes)
    assert "my_secret_run_token" not in json.dumps(patch.set_attributes)
    assert "meta_secret_token_424242" not in json.dumps(patch.set_attributes)
    assert "hidden_token_value" not in json.dumps(patch.set_attributes)
    # JSON-encoded metadata remains valid JSON after redaction
    assert json.loads(patch.set_attributes["langfuse.trace.metadata.auth_token"]) == "[REDACTED]"
    assert "[REDACTED]" in json.loads(patch.set_attributes["langfuse.trace.metadata.raw_note"])


def test_truncate_metadata_enforces_198_char_limit_and_drops_secrets() -> None:
    meta = truncate_metadata(
        {
            "long_field": "x" * 300,
            "api_key": "should_be_dropped",
            "note": "ok",
        }
    )
    assert "api_key" not in meta
    assert len(meta["long_field"]) <= 198
    assert meta["note"] == "ok"


def test_export_run_trace_follows_cursor_and_writes_decision_records(tmp_path) -> None:
    obs_pages = {
        None: SimpleNamespace(
            data=[
                {"id": "obs-1", "name": "credit_read_desk", "type": "TOOL", "input": {}, "output": {"week": 1}},
            ],
            meta=SimpleNamespace(cursor="cursor-page-2"),
        ),
        "cursor-page-2": SimpleNamespace(
            data=[
                {
                    "id": "obs-2",
                    "name": "guardrail.funds_cap",
                    "type": "GUARDRAIL",
                    "input": {"borrower_id": "B1"},
                    "output": {"check_refused": True},
                },
            ],
            meta=SimpleNamespace(cursor=None),
        ),
    }

    class FakeObservationsAPI:
        def __init__(self) -> None:
            self.calls: list[dict] = []

        def get_many(self, **kwargs):
            self.calls.append(kwargs)
            return obs_pages[kwargs.get("cursor")]

    class FakeScoresAPI:
        def __init__(self) -> None:
            self.calls: list[dict] = []

        def get_many(self, **kwargs):
            self.calls.append(kwargs)
            if kwargs.get("cursor") is None:
                return SimpleNamespace(
                    data=[{"name": "check_refused", "value": 1, "comment": "funds_cap: capped"}],
                    meta=SimpleNamespace(cursor="score-cursor-2"),
                )
            return SimpleNamespace(
                data=[{"name": "check_refused", "value": 1, "comment": "group_cap: blocked"}],
                meta=SimpleNamespace(cursor=None),
            )

    class FakeLangfuseClient:
        def __init__(self) -> None:
            self.api = SimpleNamespace(observations=FakeObservationsAPI(), scores=FakeScoresAPI())

        def create_trace_id(self, *, seed: str) -> str:
            return "a" * 32

        def get_trace_url(self, *, trace_id: str) -> str:
            return f"https://cloud.langfuse.com/trace/{trace_id}"

    fake = FakeLangfuseClient()
    base = load_settings()
    settings = base.__class__(**{**base.__dict__, "runs_dir": tmp_path})

    exported = export_run_trace(
        run_id="run-export-test",
        wait_seconds=0,
        settings=settings,
        client=fake,
    )

    assert exported["trace_id"] == "a" * 32
    assert exported["trace_url"] == f"https://cloud.langfuse.com/trace/{'a' * 32}"
    assert exported["observation_count"] == 2
    assert exported["score_count"] == 2
    assert fake.api.observations.calls[0]["fields"] == "basic,io"
    assert fake.api.observations.calls[1]["cursor"] == "cursor-page-2"
    assert fake.api.scores.calls[0]["fields"] == "subject"
    assert fake.api.scores.calls[1]["cursor"] == "score-cursor-2"
    assert (tmp_path / "run-export-test" / "trace_export.json").exists()
    assert (tmp_path / "run-export-test" / "decisions.md").exists()
