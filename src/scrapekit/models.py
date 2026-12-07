"""Output schemas. Add a model here (and name it in the YAML) for a new client site."""
from __future__ import annotations

from pydantic import BaseModel, Field, field_validator


class Book(BaseModel):
    title: str = Field(min_length=1)
    price: float = Field(gt=0, lt=10_000)
    rating: int = Field(ge=1, le=5)
    in_stock: bool
    url: str = Field(pattern=r"^https?://")
    upc: str | None = None
    category: str | None = None
    stock_count: int | None = Field(default=None, ge=0)
    description: str | None = None


class Quote(BaseModel):
    text: str = Field(min_length=1)
    author: str = Field(min_length=1)
    tags: list[str] = Field(default_factory=list)
    author_url: str | None = None

    @field_validator("tags")
    @classmethod
    def _tags_clean(cls, v: list[str]) -> list[str]:
        return [t.strip().lower() for t in v if t.strip()]


MODELS: dict[str, type[BaseModel]] = {"book": Book, "quote": Quote}

# Fields that must be present. Anything else declared in the YAML is optional.
def required_fields(model: type[BaseModel]) -> set[str]:
    return {n for n, f in model.model_fields.items() if f.is_required()}
