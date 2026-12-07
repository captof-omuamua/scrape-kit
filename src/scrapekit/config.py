"""YAML spider configuration, validated with pydantic so typos fail fast."""
from __future__ import annotations

from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field


class FieldSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    selector: str | None = None      # CSS selector relative to the item; None = the item itself
    attr: str | None = None          # read an attribute instead of text
    type: Literal["text", "price", "int", "rating", "instock", "url"] = "text"
    multi: bool = False              # collect all matches into a list
    regex: str | None = None         # first capture group applied to the raw text
    strip: str | None = None         # characters to strip from both ends of the text


class ListingSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    item: str                        # CSS selector for one record on a listing page
    fields: dict[str, FieldSpec]
    next: str | None = None          # CSS selector of the "next page" link
    max_pages: int = 500
    scroll: bool = False             # infinite scroll (JS mode)
    max_scrolls: int = 40


class DetailSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url_field: str = "url"           # listing field holding the detail-page URL
    fields: dict[str, FieldSpec]


class SpiderConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    description: str = ""
    start_url: str
    mode: Literal["static", "js"] = "static"
    model: str                       # name of the pydantic model in scrapekit.models
    key: list[str]                   # fields that identify a record (dedupe + diffing)
    label: str                       # field shown in reports for a record
    currency: str = ""
    user_agent: str = "scrape-kit/0.1 (portfolio demo; polite practice-site crawler)"
    delay: float = 0.25              # minimum seconds between requests to a host
    jitter: float = 0.1
    retries: int = 4
    backoff: float = 1.0
    timeout: float = 20.0
    respect_robots: bool = True
    wait_for: str | None = None      # JS mode: selector to wait for after navigation
    listing: ListingSpec
    detail: DetailSpec | None = None

    def all_fields(self) -> dict[str, FieldSpec]:
        out = dict(self.listing.fields)
        if self.detail:
            out.update(self.detail.fields)
        return out


def load_config(path: str | Path) -> SpiderConfig:
    with open(path, encoding="utf-8") as fh:
        return SpiderConfig.model_validate(yaml.safe_load(fh))


def find_config(name: str, config_dir: Path) -> Path:
    for cand in (Path(name), config_dir / f"{name}.yaml", config_dir / f"{name.replace('-', '_')}.yaml"):
        if cand.suffix == ".yaml" and cand.is_file():
            return cand
    raise FileNotFoundError(f"no config for '{name}' in {config_dir} (try: {', '.join(p.stem for p in config_dir.glob('*.yaml'))})")
