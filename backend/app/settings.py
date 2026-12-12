from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=None, extra="ignore")

    xai_api_key: str | None = None
    xai_base_url: str = "https://api.x.ai/v1"
    xai_model: str = "grok-4.7"  # override with XAI_MODEL
    db_path: str = "sessions.db"
    # frontend dev origin: python3 -m http.server 4173
    cors_origins: str = "http://localhost:4173,http://127.0.0.1:4173,http://localhost:5173,http://localhost:3000"
    max_tool_rounds: int = 10

    # Mock mode: scripted run, no API key needed (MOCK_LLM=1)
    mock_llm: bool = False
    mock_delay: float = 0.6  # seconds between scripted steps (set 0 in tests)

    # connector keys (all optional; tools return a "not configured" error if missing)
    gmail_access_token: str | None = None
    gmail_refresh_token: str | None = None
    google_client_id: str | None = None
    google_client_secret: str | None = None
    sendgrid_from_email: str | None = None
    sendgrid_api_key: str | None = None


settings = Settings()
