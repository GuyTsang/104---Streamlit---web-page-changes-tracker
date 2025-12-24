from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml


@dataclass(frozen=True)
class PageConfig:
    name: str
    url: str
    selector: str | None = None
    enabled: bool = True
    headers: dict[str, str] = field(default_factory=dict)


def load_pages_config(config_path: str | Path) -> list[PageConfig]:
    path = Path(config_path)
    if not path.exists():
        raise FileNotFoundError(f"Config not found: {path}")

    raw: dict[str, Any] = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    pages_raw = raw.get("pages") or []

    pages: list[PageConfig] = []
    for item in pages_raw:
        if not isinstance(item, dict):
            continue
        pages.append(
            PageConfig(
                name=str(item.get("name") or item.get("url") or "(unnamed)"),
                url=str(item.get("url") or "").strip(),
                selector=(str(item.get("selector")).strip() if item.get("selector") else None),
                enabled=bool(item.get("enabled", True)),
                headers=dict(item.get("headers") or {}),
            )
        )

    # Filter out invalid entries
    return [p for p in pages if p.url]


def dump_pages_config(pages: list[PageConfig]) -> dict[str, Any]:
    return {
        "pages": [
            {
                "name": p.name,
                "url": p.url,
                **({"selector": p.selector} if p.selector else {}),
                "enabled": bool(p.enabled),
                **({"headers": p.headers} if p.headers else {}),
            }
            for p in pages
        ]
    }


def save_pages_config(config_path: str | Path, pages: list[PageConfig]) -> None:
    path = Path(config_path)
    payload = dump_pages_config(pages)
    path.write_text(yaml.safe_dump(payload, sort_keys=False, allow_unicode=True), encoding="utf-8")
