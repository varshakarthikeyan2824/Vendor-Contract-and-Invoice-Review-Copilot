from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql://copilot:change_me@localhost:5432/invoices"
    anthropic_api_key: str = ""
    llm_model: str = "claude-sonnet-4-6"
    embedding_model: str = "sentence-transformers/all-MiniLM-L6-v2"
    controller_threshold: float = 500000
    n8n_webhook_url: str = ""


settings = Settings()
