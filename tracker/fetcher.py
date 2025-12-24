from __future__ import annotations

import re
from dataclasses import dataclass

import requests
from bs4 import BeautifulSoup


@dataclass(frozen=True)
class FetchResult:
    url: str
    status_code: int | None
    content_type: str | None
    text: str | None
    error: str | None


_DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    )
}


def _normalize_whitespace(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t\f\v]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def extract_track_text(html: str, selector: str | None = None) -> str:
    soup = BeautifulSoup(html, "lxml")

    # Remove noisy nodes
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()

    if selector:
        selected = soup.select(selector)
        if selected:
            # join multiple elements if selector matches more than one
            text = "\n\n".join(el.get_text("\n", strip=True) for el in selected)
            return _normalize_whitespace(text)

    # Fallback: whole document text
    text = soup.get_text("\n", strip=True)
    return _normalize_whitespace(text)


def fetch_page(url: str, *, timeout_s: int = 25, headers: dict[str, str] | None = None) -> FetchResult:
    merged_headers = dict(_DEFAULT_HEADERS)
    if headers:
        merged_headers.update(headers)

    try:
        resp = requests.get(url, headers=merged_headers, timeout=timeout_s)
        ct = resp.headers.get("Content-Type")
        # requests will guess encoding; keep resp.text
        return FetchResult(
            url=url,
            status_code=resp.status_code,
            content_type=ct,
            text=resp.text,
            error=None,
        )
    except Exception as e:  # noqa: BLE001
        return FetchResult(url=url, status_code=None, content_type=None, text=None, error=str(e))
