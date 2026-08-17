from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=str(REPO_ROOT / ".env"), extra="ignore")

    database_url: str = f"sqlite:///{REPO_ROOT / 'colearn.db'}"
    secret_key: str = "dev-secret-change-in-prod"
    token_budget_daily: int = 200_000

    # Deployment posture. `dev_mode` off means production rules apply:
    # the placeholder secret_key is refused and cookies must be Secure.
    dev_mode: bool = True
    cookie_secure: bool = False
    cors_origins: str = "http://localhost:3100"
    # How many wrong verification codes before the code is burned.
    verification_max_attempts: int = 5

    # LLM
    llm_provider: str = "ollama"  # ollama | claude
    ollama_url: str = "http://localhost:11434"
    anthropic_api_key: str = ""
    embed_model: str = "nomic-embed-text"
    embed_dim: int = 768
    # role -> model, per provider
    ollama_tutor_model: str = "qwen2.5:7b"
    ollama_extractor_model: str = "qwen2.5:7b"
    claude_tutor_model: str = "claude-sonnet-5"
    claude_extractor_model: str = "claude-haiku-4-5-20251001"

    # Snapshot pipeline (B5)
    snapshot_window_max_messages: int = 10
    snapshot_trigger_messages: int = 6

    # Vectors (C1/C2)
    session_vector_tau_minutes: float = 30.0
    profile_half_life_days: float = 7.0

    # Matching (D1)
    match_cosine_min: float = 0.78
    live_cosine_min: float = 0.80
    label_cosine_min: float = 0.85
    match_daily_cap: int = 3
    match_expiry_days: int = 7


@lru_cache
def get_settings() -> Settings:
    settings = Settings()
    _assert_production_safe(settings)
    return settings


def _assert_production_safe(s: Settings) -> None:
    """Refuse to boot with development defaults outside development.

    secret_key signs the unsubscribe HMAC; shipping the placeholder would make
    those links forgeable for any user id.
    """
    if s.dev_mode:
        return
    problems = []
    if s.secret_key == "dev-secret-change-in-prod" or len(s.secret_key) < 32:
        problems.append(
            "secret_key is still the development placeholder (or is shorter "
            "than 32 chars). Generate one with: "
            'python -c "import secrets;print(secrets.token_hex(32))"')
    if not s.cookie_secure:
        problems.append(
            "cookie_secure is off, so session cookies would be sent over "
            "plaintext. Set COOKIE_SECURE=true.")
    if problems:
        raise RuntimeError(
            "Refusing to start with DEV_MODE=false:\n  - "
            + "\n  - ".join(problems))
