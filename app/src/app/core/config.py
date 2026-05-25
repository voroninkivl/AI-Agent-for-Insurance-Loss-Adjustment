from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    project_name: str = "insurance-ai-mvp"
    app_env: str = "local"
    app_role: str = "api"
    log_level: str = "INFO"

    database_url: str = "postgresql+asyncpg://app:app@db:5432/insurance_ai_mvp"
    local_assets_root: str = "/app"
    process_requests_inline: bool = False

    kafka_bootstrap_servers: str = "kafka:9092"
    kafka_results_topic: str = "analysis.results.v1"

    worker_poll_interval_seconds: float = 1.0
    worker_error_backoff_seconds: float = 2.0

    minio_endpoint: str = "http://minio:9000"
    minio_access_key: str = "minioadmin"
    minio_secret_key: str = "minioadmin"
    minio_bucket: str = "prompt-assets"
    minio_secure: bool = False
    upload_max_bytes: int = 10 * 1024 * 1024

    jwt_secret_key: str = "loss-adjustment-analyzer-local-dev-secret-change-me"
    jwt_access_token_expire_minutes: int = 8 * 60

    llm_primary_provider: str = "gemini"
    llm_fallback_provider: str = "gigachat"
    llm_timeout_seconds: int = 60
    llm_temperature: float = 0.1
    llm_proxy_url: str | None = None
    llm_analysis_fallback_model: str | None = None
    llm_judge_fallback_model: str | None = None

    gemini_base_url: str = "https://generativelanguage.googleapis.com/v1beta/openai/"
    gemini_api_key: str | None = None
    gemini_model: str = "gemini-2.5-flash"

    gigachat_base_url: str = "https://gigachat.devices.sberbank.ru/api/v1"
    gigachat_auth_url: str = "https://ngw.devices.sberbank.ru:9443/api/v2/oauth"
    gigachat_auth_key: str | None = None
    gigachat_scope: str = "GIGACHAT_API_PERS"
    gigachat_model: str = "GigaChat"
    gigachat_verify_ssl: bool = True

    qdrant_url: str = "http://qdrant:6333"
    qdrant_api_key: str | None = None
    embedding_model_name: str = "intfloat/multilingual-e5-large"
    rag_top_k_raw: int = 12
    rag_top_k_final: int = 5
    rag_max_chunks_per_document: int = 2
    rag_auto_ingest: bool = True

    seed_data: bool = True

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


settings = Settings()
