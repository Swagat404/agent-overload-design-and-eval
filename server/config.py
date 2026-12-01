"""Simplified configuration management."""

import os
from functools import lru_cache
from pathlib import Path
from typing import List, Optional

from pydantic import BaseModel, Field


def _load_env_file() -> None:
    """Load .env from root directory if present."""
    env_path = Path(__file__).parent.parent / ".env"
    if not env_path.is_file():
        return
    try:
        for line in env_path.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if stripped and not stripped.startswith("#") and "=" in stripped:
                key, value = stripped.split("=", 1)
                key, value = key.strip(), value.strip().strip("'\"")
                if key and value and key not in os.environ:
                    os.environ[key] = value
    except Exception:
        pass


_load_env_file()


DEFAULT_APP_NAME = "OpenPoke Server"
DEFAULT_APP_VERSION = "0.3.0"


def _env_int(name: str, fallback: int) -> int:
    try:
        return int(os.getenv(name, str(fallback)))
    except (TypeError, ValueError):
        return fallback


class Settings(BaseModel):
    """Application settings with lightweight env fallbacks."""

    # App metadata
    app_name: str = Field(default=DEFAULT_APP_NAME)
    app_version: str = Field(default=DEFAULT_APP_VERSION)

    # Server runtime
    server_host: str = Field(default=os.getenv("OPENPOKE_HOST", "0.0.0.0"))
    server_port: int = Field(default=_env_int("OPENPOKE_PORT", 8001))

    # LLM model selection
    interaction_agent_model: str = Field(default=os.getenv("OPENPOKE_MODEL", "anthropic/claude-haiku-5.5"))
    execution_agent_model: str = Field(default=os.getenv("OPENPOKE_MODEL", "anthropic/claude-haiku-5.5"))
    execution_agent_search_model: str = Field(default=os.getenv("OPENPOKE_MODEL", "anthropic/claude-haiku-5.5"))
    summarizer_model: str = Field(default=os.getenv("OPENPOKE_MODEL", "anthropic/claude-haiku-5.5"))
    email_classifier_model: str = Field(default=os.getenv("OPENPOKE_MODEL", "anthropic/claude-haiku-5.5"))

    # Credentials / integrations
    openrouter_api_key: Optional[str] = Field(default=os.getenv("OPENROUTER_API_KEY"))
    composio_gmail_auth_config_id: Optional[str] = Field(default=os.getenv("COMPOSIO_GMAIL_AUTH_CONFIG_ID"))
    composio_api_key: Optional[str] = Field(default=os.getenv("COMPOSIO_API_KEY"))

    # HTTP behaviour
    cors_allow_origins_raw: str = Field(default=os.getenv("OPENPOKE_CORS_ALLOW_ORIGINS", "*"))
    enable_docs: bool = Field(default=os.getenv("OPENPOKE_ENABLE_DOCS", "1") != "0")
    docs_url: Optional[str] = Field(default=os.getenv("OPENPOKE_DOCS_URL", "/docs"))

    # Summarisation controls
    # Compaction of the coordinator's chat by size, not message count, as Hermes Agent does. When the chat not
    # yet summarized passes this many tokens (rough: characters / 4), everything but the newest messages is
    # folded into the summary. A fixed trigger sized for a lean chat (every message re-reads the whole chat),
    # not a share of the model's window. 0 turns compaction off.
    summary_trigger_tokens: int = Field(default=_env_int("OPENPOKE_SUMMARY_TRIGGER_TOKENS", 8000))
    summary_keep_last: int = Field(default=_env_int("OPENPOKE_SUMMARY_KEEP_LAST", 20))  # like Hermes Agent's protect_last_n (20)

    # "stateless" (default): execution agents are disposable jobs and memory is
    # keyed by mailbox ids (thread, draft, person, trigger), not held by agents.
    # "legacy" reproduces upstream exactly (persistent named agents, full logs,
    # global result batch) so evals can A/B the two.
    architecture: str = Field(default=os.getenv("OPENPOKE_ARCH", "stateless"))
    result_join_seconds: float = Field(default=float(os.getenv("OPENPOKE_RESULT_JOIN_SECONDS", "20")))
    # upstream hard-codes 90s, which cuts off ordinary multi-step work (several searches, then a draft) mid-way.
    # 600s leaves room for long jobs while still ending a stuck one.
    job_timeout_seconds: float = Field(default=float(os.getenv("OPENPOKE_JOB_TIMEOUT_SECONDS", "600")))
    max_running_jobs: int = Field(default=_env_int("OPENPOKE_MAX_RUNNING_JOBS", 4))
    # upstream allows a worker 8 steps and discards its work at the 9th; Hermes Agent's default is 90
    job_max_steps: int = Field(default=_env_int("OPENPOKE_JOB_MAX_STEPS", 30))
    report_chars: int = Field(default=_env_int("OPENPOKE_REPORT_CHARS", 3500))

    # notes keyed by ids; "off" gives the control: disposable jobs with no memory of their own
    notes_enabled: bool = Field(default=os.getenv("OPENPOKE_NOTES", "on") != "off")
    # email watches are always on with disposable jobs. "on" also gives them to upstream's persistent agents
    # (legacy mode): the fair baseline of persistent agents with the watcher fixed. Off by default, so legacy
    # mode stays upstream as shipped.
    legacy_email_watches: bool = Field(default=os.getenv("OPENPOKE_LEGACY_EMAIL_WATCHES", "off") == "on")
    # legacy mode only: show the coordinator just the k agents most similar to the current message (OpenPoke's own
    # suggested fix for overload: semantic search over agent descriptions). 0, the default, lists them all.
    legacy_roster_top_k: int = Field(default=_env_int("OPENPOKE_LEGACY_ROSTER_TOP_K", 0))

    @property
    def stateless(self) -> bool:
        return self.architecture != "legacy"

    @property
    def watches_on(self) -> bool:
        return self.stateless or self.legacy_email_watches

    @property
    def cors_allow_origins(self) -> List[str]:
        """Parse CORS origins from comma-separated string."""
        if self.cors_allow_origins_raw.strip() in {"", "*"}:
            return ["*"]
        return [origin.strip() for origin in self.cors_allow_origins_raw.split(",") if origin.strip()]

    @property
    def resolved_docs_url(self) -> Optional[str]:
        """Return documentation URL when docs are enabled."""
        return (self.docs_url or "/docs") if self.enable_docs else None

    @property
    def summarization_enabled(self) -> bool:
        """Flag indicating conversation summarisation is active."""
        return self.summary_trigger_tokens > 0


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Get cached settings instance."""
    return Settings()
