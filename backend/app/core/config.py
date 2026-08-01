from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=str(REPO_ROOT / ".env"), extra="ignore")

    database_url: str = f"sqlite:///{REPO_ROOT / 'colearn.db'}"
    secret_key: str = "dev-secret-change-in-prod"
    token_budget_daily: int = 200_000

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
    return Settings()
