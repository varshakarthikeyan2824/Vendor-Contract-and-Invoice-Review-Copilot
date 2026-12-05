from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql://copilot:copilot_pass@localhost:5432/invoices"
    groq_api_key: str = ""
    llm_base_url: str = "https://api.groq.com/openai/v1"
    llm_model: str = "qwen/qwen3.8-27b"
    vision_model: str = "qwen/qwen3.8-27b"
    embedding_model: str = "BAAI/bge-small-en-v1.5"
    embedding_cache_dir: str = ".cache/fastembed"
    contracts_dir: str = "data/contracts"
    min_confidence: float = 0.8
    upload_dir: str = "data/uploads"
    agent_model: str = "openai/gpt-oss-120b"
    min_relevance: float = 0.55
    controller_threshold: float = 500000
    n8n_webhook_url: str = ""
    n8n_webhook_secret: str = ""


settings = Settings()
