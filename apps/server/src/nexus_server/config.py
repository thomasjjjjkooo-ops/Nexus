import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    database_url: str = "sqlite:///./nexus.db"

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(database_url=os.environ.get("NEXUS_DATABASE_URL", cls.database_url))
