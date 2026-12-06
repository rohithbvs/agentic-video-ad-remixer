from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    database_url: str = "postgresql+psycopg2://remixer:remixer@localhost:5432/remixer_db"
    media_root: str = "/data/media"
    font_path: str = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"

    kafka_bootstrap_servers: str = "localhost:9092"
    topic_job_requested: str = "ad.job.requested"
    topic_edl_generated: str = "ad.edl.generated"
    topic_render_ready: str = "ad.render.ready"
    topic_dlq: str = "ad.job.dlq"

    llm_provider: str = "mock"  # 'mock' or 'gemini'
    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.5-flash-lite"

    critic_pass_threshold: float = 0.75
    max_versions: int = 4
    simulate_v1_critique_fail: bool = True

    # Google Ads (developer tokens sunset 2026-09-09 — not required)
    google_ads_customer_id: str = "7156360074"
    google_ads_login_customer_id: str = ""  # MCC id if accessing via manager; else leave empty
    google_oauth_client_secrets_file: str = ""
    google_oauth_token_file: str = "/data/media/.secrets/google_ads_token.json"
    google_oauth_redirect_uri: str = "http://localhost:8000/oauth2/callback/google"
    public_base_url: str = "http://localhost:8000"

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


settings = Settings()
