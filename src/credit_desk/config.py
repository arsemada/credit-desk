"""Environment-driven configuration for the Credit Desk operator.

Loads `.env` explicitly via `python-dotenv` before Langfuse or any HTTP clients
initialize, and never logs or exposes secrets.
"""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv

# Resolve repository root (src/credit_desk/config.py -> repo root)
REPO_ROOT = Path(__file__).resolve().parents[2]


def load_env_file(env_path: Path | None = None) -> None:
    """Explicitly load `.env` from the repository root without overriding live env."""
    target = env_path or (REPO_ROOT / ".env")
    if target.exists():
        load_dotenv(dotenv_path=target, override=False)
    else:
        load_dotenv(override=False)


# Load `.env` immediately on module import so Langfuse v5 sees LANGFUSE_* vars.
load_env_file()


@lru_cache(maxsize=1)
def get_git_short_sha() -> str:
    """Return the current git short SHA for trace versioning, or 'dev' if unavailable."""
    try:
        out = subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=str(REPO_ROOT),
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=3,
        ).strip()
        return out or "dev"
    except Exception:
        return "dev"


@dataclass(frozen=True)
class Settings:
    operator_name: str
    operator_version: str
    operator_host: str
    operator_port: int
    webhook_signing_secret: str
    simhours_relay_url: str
    simhours_relay_key: str
    langfuse_public_key: str
    langfuse_secret_key: str
    langfuse_base_url: str
    llm_api_base_url: str
    llm_api_key: str
    llm_model: str
    runs_dir: Path
    git_short_sha: str

    @property
    def langfuse_configured(self) -> bool:
        return bool(self.langfuse_public_key and self.langfuse_secret_key)

    @property
    def llm_configured(self) -> bool:
        return bool(self.llm_api_key and self.llm_model)


def load_settings(env_path: Path | None = None) -> Settings:
    """Load fresh settings from environment variables after loading `.env`."""
    load_env_file(env_path)
    runs_dir_env = os.getenv("CREDIT_DESK_RUNS_DIR", "").strip()
    runs_dir = Path(runs_dir_env) if runs_dir_env else (REPO_ROOT / "runs")
    return Settings(
        operator_name=os.getenv("OPERATOR_NAME", "credit-desk-operator").strip() or "credit-desk-operator",
        operator_version=os.getenv("OPERATOR_VERSION", "0.1.0").strip() or "0.1.0",
        operator_host=os.getenv("OPERATOR_HOST", "0.0.0.0").strip() or "0.0.0.0",
        operator_port=int(os.getenv("OPERATOR_PORT", "8000")),
        webhook_signing_secret=os.getenv("WEBHOOK_SIGNING_SECRET", "").strip(),
        simhours_relay_url=os.getenv("SIMHOURS_RELAY_URL", "").strip(),
        simhours_relay_key=os.getenv("SIMHOURS_RELAY_KEY", "").strip(),
        langfuse_public_key=os.getenv("LANGFUSE_PUBLIC_KEY", "").strip(),
        langfuse_secret_key=os.getenv("LANGFUSE_SECRET_KEY", "").strip(),
        langfuse_base_url=os.getenv("LANGFUSE_BASE_URL", "https://cloud.langfuse.com").strip()
        or "https://cloud.langfuse.com",
        llm_api_base_url=os.getenv("LLM_API_BASE_URL", "").strip(),
        llm_api_key=os.getenv("LLM_API_KEY", "").strip(),
        llm_model=os.getenv("LLM_MODEL", "").strip(),
        runs_dir=runs_dir,
        git_short_sha=get_git_short_sha(),
    )
