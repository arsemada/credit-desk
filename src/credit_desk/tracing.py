"""Langfuse Python SDK v5 tracing wrapper with OTel secret redaction.

Uses ONLY Langfuse Python SDK v5 APIs:
- `from langfuse import Langfuse, observe, propagate_attributes`
- `base_url=` / `LANGFUSE_BASE_URL`
- `start_as_current_observation(as_type=...)`
- `create_trace_id(seed=run_id)`
- `score_current_span(name="check_refused", value=1, data_type="BOOLEAN")`
- `mask_otel_spans` export-stage redaction hook
- `auth_check()` gracefully on startup; clean no-op mode when keys are absent
- `flush()` on `stop` / shutdown
- `contextvars.copy_context()` helper for background threads
"""

from __future__ import annotations

import contextvars
import json
import logging
import re
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import contextmanager
from typing import Any, Callable, Iterator, TypeVar

from credit_desk.config import Settings, load_settings

logger = logging.getLogger(__name__)

T = TypeVar("T")

# Regex patterns to redact secrets/tokens before any OTel span leaves the process.
_SECRET_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{8,}"), "Bearer [REDACTED]"),
    (re.compile(r"\bwhsec_[A-Za-z0-9+/=_-]{8,}"), "whsec_[REDACTED]"),
    (re.compile(r"\bswrelay\.v1\.[A-Za-z0-9._-]{8,}"), "swrelay.v1.[REDACTED]"),
    (re.compile(r"\b(?:sk|pk)-lf-[A-Za-z0-9_-]{8,}"), "[REDACTED_LF_KEY]"),
    (re.compile(r"\bsk-[A-Za-z0-9_-]{16,}"), "sk-[REDACTED]"),
    (re.compile(r"(?i)(token|secret|api_key|authorization|password)(\"|\'|\s*[:=]\s*\"?\'?)([^\s,\"\'}]{6,})"), r"\1\2[REDACTED]"),
]

_SENSITIVE_KEY_SUBSTRINGS = ("token", "secret", "password", "authorization", "api_key", "apikey", "bearer")


def redact_text(text: str) -> str:
    """Redact bearer tokens, webhook secrets, and API keys from free text."""
    result = text
    for pattern, replacement in _SECRET_PATTERNS:
        result = pattern.sub(replacement, result)
    return result


def redact_data(value: Any) -> Any:
    """Recursively redact sensitive keys and token strings from structured payloads."""
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, dict):
        sanitized: dict[str, Any] = {}
        for k, v in value.items():
            key_l = str(k).lower()
            if any(tok in key_l for tok in _SENSITIVE_KEY_SUBSTRINGS):
                sanitized[k] = "[REDACTED]"
            else:
                sanitized[k] = redact_data(v)
        return sanitized
    if isinstance(value, list):
        return [redact_data(item) for item in value]
    if isinstance(value, tuple):
        return tuple(redact_data(item) for item in value)
    return value


def truncate_metadata(metadata: dict[str, Any] | None, max_len: int = 198) -> dict[str, str]:
    """Ensure every propagated metadata value is a redacted string <= 198 chars."""
    if not metadata:
        return {}
    clean: dict[str, str] = {}
    for k, v in metadata.items():
        key_l = str(k).lower()
        if any(tok in key_l for tok in _SENSITIVE_KEY_SUBSTRINGS):
            continue
        text = redact_text(str(v))
        if len(text) > max_len:
            text = text[: max_len - 3] + "..."
        clean[str(k)] = text
    return clean


_METADATA_ATTR_PREFIXES = (
    "langfuse.trace.metadata.",
    "langfuse.observation.metadata.",
)


def mask_otel_spans(*, params: Any) -> Any:
    """Langfuse SDK v5 export-stage hook redacting secrets from all OTel spans."""
    try:
        from langfuse.types import MaskOtelSpansResult, OtelSpanPatch
    except Exception:
        return None

    patches: dict[Any, Any] = {}
    spans = getattr(params, "spans", None) or {}
    for identifier, span in spans.items():
        attrs = getattr(span, "attributes", None) or {}
        set_attrs: dict[str, Any] = {}
        for attr_key, attr_val in attrs.items():
            key_s = str(attr_key)
            key_l = key_s.lower()
            is_meta = key_s.startswith(_METADATA_ATTR_PREFIXES)
            if any(tok in key_l for tok in _SENSITIVE_KEY_SUBSTRINGS):
                set_attrs[attr_key] = json.dumps("[REDACTED]") if is_meta else "[REDACTED]"
            elif isinstance(attr_val, str):
                if is_meta:
                    try:
                        decoded = json.loads(attr_val)
                    except json.JSONDecodeError:
                        decoded = attr_val
                    redacted_obj = redact_data(decoded)
                    if redacted_obj != decoded:
                        set_attrs[attr_key] = json.dumps(redacted_obj)
                else:
                    redacted = redact_text(attr_val)
                    if redacted != attr_val:
                        set_attrs[attr_key] = redacted
            elif isinstance(attr_val, (list, tuple)):
                changed = False
                new_items = []
                for item in attr_val:
                    if isinstance(item, str):
                        r = redact_text(item)
                        changed = changed or (r != item)
                        new_items.append(r)
                    else:
                        new_items.append(item)
                if changed:
                    set_attrs[attr_key] = tuple(new_items) if isinstance(attr_val, tuple) else new_items
        if set_attrs:
            patches[identifier] = OtelSpanPatch(set_attributes=set_attrs)

    return MaskOtelSpansResult(span_patches=patches)


class _NoOpObservation:
    """Drop-in no-op observation returned when Langfuse tracing is disabled."""

    def update(self, **kwargs: Any) -> None:
        return None

    def score(self, **kwargs: Any) -> None:
        return None


class CreditDeskTracer:
    """Manages Langfuse v5 client lifecycle, trace hierarchy, and guardrail scoring."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or load_settings()
        self._client: Any | None = None
        self._enabled: bool = False
        self._auth_ok: bool = False
        self._sdk_available: bool = False
        self._executor: ThreadPoolExecutor | None = None

    @property
    def enabled(self) -> bool:
        return self._enabled and self._client is not None

    @property
    def auth_ok(self) -> bool:
        return self._auth_ok

    @property
    def client(self) -> Any | None:
        return self._client

    def startup(self) -> bool:
        """Initialize Langfuse v5 when keys exist and run `auth_check()` gracefully."""
        if not self.settings.langfuse_configured:
            self._enabled = False
            self._auth_ok = False
            logger.info("Langfuse keys absent; tracing disabled cleanly.")
            return False

        try:
            from langfuse import Langfuse

            self._sdk_available = True
            self._client = Langfuse(
                public_key=self.settings.langfuse_public_key,
                secret_key=self.settings.langfuse_secret_key,
                base_url=self.settings.langfuse_base_url,
                mask_otel_spans=mask_otel_spans,
            )
            ok = bool(self._client.auth_check())
            self._auth_ok = ok
            self._enabled = ok
            if not ok:
                logger.warning("Langfuse auth_check() returned False; tracing disabled.")
            else:
                logger.info("Langfuse v5 tracing initialized and authenticated.")
            return ok
        except Exception as exc:
            self._client = None
            self._enabled = False
            self._auth_ok = False
            logger.warning("Langfuse startup unavailable (%s); continuing with tracing disabled.", type(exc).__name__)
            return False

    def create_run_trace_id(self, run_id: str) -> str:
        """Return a deterministic 32-hex trace_id seeded from `run_id`."""
        if self._client is not None:
            try:
                return str(self._client.create_trace_id(seed=run_id))
            except Exception:
                pass
        try:
            from langfuse import Langfuse

            return str(Langfuse.create_trace_id(seed=run_id))
        except Exception:
            import hashlib

            return hashlib.sha256(run_id.encode("utf-8")).hexdigest()[:32]

    def get_trace_url(self, trace_id: str | None = None) -> str | None:
        if not self.enabled or self._client is None:
            return None
        try:
            return self._client.get_trace_url(trace_id=trace_id)
        except Exception:
            return None

    @contextmanager
    def run_span(
        self,
        *,
        run_id: str,
        name: str,
        mode: str,
        metadata: dict[str, Any] | None = None,
        input_data: Any = None,
    ) -> Iterator[Any]:
        """Open a top-level or tick span attached to the run's deterministic trace_id."""
        if not self.enabled or self._client is None:
            yield _NoOpObservation()
            return

        from langfuse import propagate_attributes

        trace_id = self.create_run_trace_id(run_id)
        safe_meta = truncate_metadata(metadata)
        safe_input = redact_data(input_data) if input_data is not None else None
        tags = [mode if mode in {"practice", "graded"} else "practice"]

        with self._client.start_as_current_observation(
            as_type="span",
            name=redact_text(name),
            trace_context={"trace_id": trace_id},
            input=safe_input,
        ) as obs:
            with propagate_attributes(
                session_id=run_id,
                version=self.settings.git_short_sha,
                tags=tags,
                metadata=safe_meta,
            ):
                yield obs

    @contextmanager
    def observation(
        self,
        *,
        as_type: str,
        name: str,
        input_data: Any = None,
        model: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> Iterator[Any]:
        """Open a child observation (`tool`, `generation`, `guardrail`, or `span`)."""
        if not self.enabled or self._client is None:
            yield _NoOpObservation()
            return

        kwargs: dict[str, Any] = {
            "as_type": as_type,
            "name": redact_text(name),
            "input": redact_data(input_data) if input_data is not None else None,
        }
        if model:
            kwargs["model"] = model
        if metadata:
            kwargs["metadata"] = truncate_metadata(metadata)

        try:
            cm = self._client.start_as_current_observation(**kwargs)
        except Exception:
            # Fallback to `span` if an SDK build does not accept a specialized type
            kwargs["as_type"] = "span"
            cm = self._client.start_as_current_observation(**kwargs)

        with cm as obs:
            yield obs

    def score_check_refused(self, *, reason: str, guardrail: str) -> None:
        """Attach boolean score `check_refused=1` on the active guardrail span."""
        if not self.enabled or self._client is None:
            return
        safe_comment = redact_text(f"{guardrail}: {reason}")[:198]
        try:
            self._client.score_current_span(
                name="check_refused",
                value=1,
                data_type="BOOLEAN",
                comment=safe_comment,
            )
        except Exception as exc:
            logger.debug("score_current_span skipped: %s", type(exc).__name__)

    def submit_in_thread(self, fn: Callable[..., T], *args: Any, **kwargs: Any) -> Future[T]:
        """Run a callable in a worker thread while preserving OTel/Langfuse contextvars."""
        if self._executor is None:
            self._executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="credit-desk-bg")
        ctx = contextvars.copy_context()
        return self._executor.submit(ctx.run, fn, *args, **kwargs)

    def flush(self) -> None:
        if self._client is not None:
            try:
                self._client.flush()
            except Exception as exc:
                logger.debug("Langfuse flush failed gracefully: %s", type(exc).__name__)

    def shutdown(self) -> None:
        self.flush()
        if self._executor is not None:
            self._executor.shutdown(wait=False)
            self._executor = None


# Re-export v5 `observe` decorator for callers that want declarative instrumentation.
try:
    from langfuse import observe as langfuse_observe
except Exception:

    def langfuse_observe(*args: Any, **kwargs: Any) -> Any:  # type: ignore[misc]
        def _decorator(fn: Callable[..., Any]) -> Callable[..., Any]:
            return fn

        return _decorator
