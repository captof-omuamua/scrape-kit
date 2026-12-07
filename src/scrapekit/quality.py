"""Dedupe + pydantic validation + data-quality statistics for one run."""
from __future__ import annotations

import hashlib
from typing import Any

from pydantic import ValidationError

from .config import SpiderConfig
from .models import MODELS, required_fields


def make_key(cfg: SpiderConfig, data: dict[str, Any]) -> str:
    basis = "|".join(str(data.get(f) or "").strip().lower() for f in cfg.key)
    if not basis.strip("|"):
        basis = repr(sorted(data.items(), key=lambda kv: kv[0]))
    return hashlib.sha1(basis.encode()).hexdigest()[:16]


def _label(cfg: SpiderConfig, data: dict) -> str:
    v = str(data.get(cfg.label) or "(unlabelled)")
    return v if len(v) <= 80 else v[:77] + "..."


def _is_empty(v: Any) -> bool:
    return v is None or v == "" or v == []


def build_dataset(cfg: SpiderConfig, raw: list[tuple[str, dict]]):
    """Returns (valid_items[(key,label,data)], issues[dict], stats[dict])."""
    model = MODELS[cfg.model]
    req = required_fields(model)
    declared = list(cfg.all_fields())

    missing = {f: 0 for f in declared}
    for _, d in raw:
        for f in declared:
            if _is_empty(d.get(f)):
                missing[f] += 1

    issues: list[dict] = []
    seen: set[str] = set()
    valid: list[tuple[str, str, dict]] = []
    unique = invalid = 0
    for key, data in raw:
        label = _label(cfg, data)
        if key in seen:
            issues.append(dict(key=key, label=label, kind="duplicate", field="", detail="same key already seen in this run"))
            continue
        seen.add(key)
        unique += 1
        try:
            obj = model.model_validate(data)
        except ValidationError as e:
            invalid += 1
            for err in e.errors():
                field = str(err["loc"][0]) if err["loc"] else ""
                is_missing = err["type"] == "missing" or data.get(field) in (None, "")
                if is_missing and field in req:
                    kind = "missing_field"
                elif field == "price":
                    kind = "bad_price"
                else:
                    kind = "invalid_value"
                shown = repr(data.get(field))[:60]
                issues.append(dict(key=key, label=label, kind=kind, field=field, detail=f"{err['msg']} (got {shown})"))
            continue
        valid.append((key, label, obj.model_dump(mode="json")))

    kinds: dict[str, int] = {}
    for i in issues:
        kinds[i["kind"]] = kinds.get(i["kind"], 0) + 1
    stats = {
        "raw_records": len(raw),
        "unique_records": unique,
        "duplicates": len(raw) - unique,
        "valid": len(valid),
        "invalid": invalid,
        "pass_rate": round(len(valid) / unique, 4) if unique else 0.0,
        "missing_by_field": missing,
        "required_fields": sorted(req),
        "issue_counts": kinds,
    }
    return valid, issues, stats
