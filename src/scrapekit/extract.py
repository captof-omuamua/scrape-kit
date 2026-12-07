"""Turn HTML + field specs into plain dicts. Unparseable values are passed through
as raw strings so pydantic validation (not silent coercion) decides what is bad."""
from __future__ import annotations

import re
from typing import Any
from urllib.parse import urljoin

from selectolax.lexbor import LexborHTMLParser as HTMLParser, LexborNode as Node

from .config import FieldSpec

_RATINGS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5}


def parse_html(html: str) -> HTMLParser:
    return HTMLParser(html)


def _raw_values(node: Node, spec: FieldSpec) -> list[str]:
    nodes = [node] if spec.selector is None else node.css(spec.selector)
    if not spec.multi:
        nodes = nodes[:1]
    out: list[str] = []
    for n in nodes:
        if spec.type == "rating" and not spec.attr:
            val = n.attributes.get("class") or ""
        elif spec.attr or spec.type == "url":
            val = n.attributes.get(spec.attr or "href") or ""
        else:
            val = n.text(strip=True)
        if spec.strip:
            val = val.strip(spec.strip + " \t\r\n")
        if spec.regex:
            m = re.search(spec.regex, val)
            val = m.group(1) if m else ""
        val = val.strip()
        if val:
            out.append(val)
    return out


def _convert(val: str, spec: FieldSpec, base_url: str) -> Any:
    t = spec.type
    if t == "price":
        m = re.search(r"\d[\d,]*(?:\.\d+)?", val)
        # text present but no number in it -> hand back the raw text so validation flags a bad price
        return float(m.group().replace(",", "")) if m else val
    if t == "int":
        m = re.search(r"-?\d+", val)
        return int(m.group()) if m else val
    if t == "rating":
        for word in val.lower().split():
            if word in _RATINGS:
                return _RATINGS[word]
        return val
    if t == "instock":
        return "in stock" in val.lower()
    if t == "url":
        return urljoin(base_url, val)
    return val


def extract_fields(node: Node, fields: dict[str, FieldSpec], base_url: str) -> dict[str, Any]:
    rec: dict[str, Any] = {}
    for name, spec in fields.items():
        vals = _raw_values(node, spec)
        if spec.multi:
            rec[name] = [_convert(v, spec, base_url) for v in vals]
        else:
            rec[name] = _convert(vals[0], spec, base_url) if vals else None
    return rec


def next_page_url(tree: HTMLParser, selector: str | None, base_url: str) -> str | None:
    if not selector:
        return None
    n = tree.css_first(selector)
    href = n.attributes.get("href") if n else None
    return urljoin(base_url, href) if href else None
