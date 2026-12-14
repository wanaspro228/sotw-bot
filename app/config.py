from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    bot_token: str
    admin_group_id: int
    admin_ids: str = ""
    webapp_url: str = "https://example.com/"
    database_url: str = "sqlite+aiosqlite:///./sotw.db"
    api_host: str = "0.0.0.0"
    api_port: int = 8000
    start_image_url: str = ""
    delivery_timezone: str = "Europe/Helsinki"
    delivery_schedule_hour: int = 9

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @property
    def admins(self) -> set[int]:
        return {
            int(value.strip())
            for value in self.admin_ids.split(",")
            if value.strip().isdigit()
        }


settings = Settings()
