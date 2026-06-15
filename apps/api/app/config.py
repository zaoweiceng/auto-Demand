from functools import lru_cache
from pathlib import Path

from platformdirs import user_data_dir
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "AutoDemand"
    api_prefix: str = "/api/v1"
    data_dir: Path = Path(user_data_dir("AutoDemand", "AutoDemand"))
    database_url: str | None = None
    default_projects_root: Path = Path.home() / "AutoDemandProjects"
    web_dist: Path = Path(__file__).parents[2] / "web" / "dist"
    command_timeout_seconds: int = 300
    max_command_output: int = 100_000
    run_migrations: bool = True

    model_config = SettingsConfigDict(
        env_prefix="AUTODEMAND_",
        env_file=".env",
        extra="ignore",
    )

    @property
    def resolved_database_url(self) -> str:
        return self.database_url or f"sqlite:///{self.data_dir / 'autodemand.db'}"


@lru_cache
def get_settings() -> Settings:
    settings = Settings()
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    return settings
