from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


DEFAULT_BUDGET = 500


class Settings(BaseSettings):
    database_url: str = "sqlite:///./twiggy.db"
    dataset_dir: str = "."
    token_ttl_hours: int = 24
    order_status_interval_seconds: int = 15
    order_simulator_enabled: bool = True
    openai_api_key: str | None = None
    openai_model: str = "gpt-4o-mini"
    mcp_server_url: str | None = None

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    @property
    def project_root(self) -> Path:
        return Path(__file__).resolve().parents[2]

    @property
    def resolved_dataset_dir(self) -> Path:
        path = Path(self.dataset_dir)
        if not path.is_absolute():
            path = self.project_root / path
        if not (path / "restaurants.json").exists():
            nested = self.project_root / "twiggy_genie_v1"
            if (nested / "restaurants.json").exists():
                return nested
        return path


settings = Settings()
