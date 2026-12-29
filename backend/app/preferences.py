import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

DATABASE = Path(__file__).resolve().parents[2] / "storage" / "opentrail.sqlite3"
SearchTerm = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=40,
                      pattern=r"^[\w.+#-][\w .+#-]*$"),
]


class Preferences(BaseModel):
    model_config = ConfigDict(extra="forbid")

    language: SearchTerm
    technology: SearchTerm | None = None
    interests: list[SearchTerm] = Field(default_factory=list, max_length=10)
    experience: Literal["beginner", "intermediate", "advanced"] = "beginner"
    complexity: Literal["small", "medium", "large"] | None = None
    contribution: Literal["bug", "feature", "documentation", "testing", "performance", "refactoring"] | None = None
    limit: int = Field(default=5, ge=1, le=10)


def open_database() -> sqlite3.Connection:
    DATABASE.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(DATABASE)
    try:
        connection.execute(
            "CREATE TABLE IF NOT EXISTS developer_profiles (id INTEGER PRIMARY KEY, profile TEXT NOT NULL)"
        )
    except sqlite3.Error:
        connection.close()
        raise
    return connection


def save_preferences(preferences: Preferences) -> Preferences:
    with closing(open_database()) as connection, connection:
        connection.execute(
            "INSERT INTO developer_profiles VALUES (1, ?) ON CONFLICT(id) DO UPDATE SET profile=excluded.profile",
            (preferences.model_dump_json(),),
        )
    return preferences


def load_preferences() -> Preferences | None:
    if not DATABASE.exists():
        return None
    with closing(open_database()) as connection:
        row = connection.execute("SELECT profile FROM developer_profiles WHERE id=1").fetchone()
    return Preferences.model_validate_json(row[0]) if row else None
