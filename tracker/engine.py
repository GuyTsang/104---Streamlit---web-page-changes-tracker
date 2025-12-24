from __future__ import annotations

from dataclasses import dataclass

from .config import PageConfig
from .db import TrackerDB, sha256_text, utc_now_iso
from .fetcher import extract_track_text, fetch_page


@dataclass(frozen=True)
class CheckOutcome:
    page_id: int
    changed: bool
    error: str | None


def check_one_page(db: TrackerDB, page: PageConfig) -> CheckOutcome:
    page_id = db.upsert_page(name=page.name, url=page.url, selector=page.selector, enabled=page.enabled)

    if not page.enabled:
        return CheckOutcome(page_id=page_id, changed=False, error=None)

    fetched_at = utc_now_iso()
    prev = db.get_latest_snapshot(page_id)

    fr = fetch_page(page.url, headers=page.headers)
    if fr.error or fr.text is None:
        db.add_snapshot(
            page_id=page_id,
            fetched_at=fetched_at,
            status_code=fr.status_code,
            error=fr.error or "Unknown fetch error",
            content_hash=None,
            content_text=None,
        )
        return CheckOutcome(page_id=page_id, changed=False, error=fr.error or "Unknown fetch error")

    track_text = extract_track_text(fr.text, selector=page.selector)
    h = sha256_text(track_text)

    after_snapshot_id = db.add_snapshot(
        page_id=page_id,
        fetched_at=fetched_at,
        status_code=fr.status_code,
        error=None,
        content_hash=h,
        content_text=track_text,
    )

    # First snapshot: no change record
    if not prev or not prev["content_hash"]:
        return CheckOutcome(page_id=page_id, changed=False, error=None)

    before_hash = str(prev["content_hash"])
    if before_hash != h:
        before_snapshot_id = int(prev["id"])
        db.add_change(
            page_id=page_id,
            changed_at=fetched_at,
            before_snapshot_id=before_snapshot_id,
            after_snapshot_id=after_snapshot_id,
            before_hash=before_hash,
            after_hash=h,
        )
        return CheckOutcome(page_id=page_id, changed=True, error=None)

    return CheckOutcome(page_id=page_id, changed=False, error=None)
