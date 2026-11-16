"""Domain schema: User and Post. Pydantic models mirroring the SQL DDL in app/db/database.py."""
from datetime import datetime

from pydantic import BaseModel
from typing import Literal


class User(BaseModel):
    id: int | None = None
    username: str
    created_at: datetime | None = None


class Post(BaseModel):
    id: int | None = None
    user_id: int
    content: str
    created_at: datetime | None = None


class FeedRequest(BaseModel):
    user_id: int
    limit: int = 20
    strategy: Literal["for_you", "chronological", "learned"] = "for_you"