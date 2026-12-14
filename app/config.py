from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    bot_token: str
    admin_group_id: int

    # Дополнительные администраторы через запятую
    admin_ids: str = ""

    # Основной администратор
    owner_id: int = 1691561590

    webapp_url: str
    database_url: str = "sqlite+aiosqlite:///./sotw.db"

    api_host: str = "0.0.0.0"
    api_port: int = 8000

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @property
    def admins(self) -> set[int]:
        result = {self.owner_id}

        for value in self.admin_ids.split(","):
            value = value.strip()
            if value.isdigit():
                result.add(int(value))

        return result


settings = Settings()
