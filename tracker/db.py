from __future__ import annotations

import hashlib
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="ignore")).hexdigest()


@dataclass(frozen=True)
class PageRow:
    id: int
    name: str
    url: str
    selector: str | None
    enabled: int
    created_at: str


@dataclass(frozen=True)
class LatestStatusRow:
    page_id: int
    last_checked_at: str | None
    last_changed_at: str | None
    last_error: str | None
    last_status_code: int | None
    latest_hash: str | None


@dataclass(frozen=True)
class ChangeRow:
    id: int
    page_id: int
    changed_at: str
    before_hash: str
    after_hash: str


@dataclass(frozen=True)
class ChangeWithPageRow:
    change_id: int
    page_id: int
    page_name: str
    url: str
    changed_at: str
    before_hash: str
    after_hash: str


class TrackerDB:
    def __init__(self, db_path: str | Path):
        self.db_path = str(db_path)
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL;")
        self._conn.execute("PRAGMA synchronous=NORMAL;")
        self.init_schema()

    def init_schema(self) -> None:
        self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS pages (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              name TEXT NOT NULL,
              url TEXT NOT NULL UNIQUE,
              selector TEXT,
              enabled INTEGER NOT NULL DEFAULT 1,
              created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS snapshots (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              page_id INTEGER NOT NULL,
              fetched_at TEXT NOT NULL,
              status_code INTEGER,
              error TEXT,
              content_hash TEXT,
              content_text TEXT,
              FOREIGN KEY(page_id) REFERENCES pages(id)
            );
            CREATE INDEX IF NOT EXISTS idx_snapshots_page_time ON snapshots(page_id, fetched_at);

            CREATE TABLE IF NOT EXISTS changes (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              page_id INTEGER NOT NULL,
              changed_at TEXT NOT NULL,
              before_snapshot_id INTEGER NOT NULL,
              after_snapshot_id INTEGER NOT NULL,
              before_hash TEXT NOT NULL,
              after_hash TEXT NOT NULL,
              FOREIGN KEY(page_id) REFERENCES pages(id)
            );
            CREATE INDEX IF NOT EXISTS idx_changes_page_time ON changes(page_id, changed_at DESC);
            """
        )
        self._conn.commit()

    def upsert_page(self, *, name: str, url: str, selector: str | None, enabled: bool) -> int:
        created_at = utc_now_iso()
        self._conn.execute(
            """
            INSERT INTO pages(name, url, selector, enabled, created_at)
            VALUES(?, ?, ?, ?, ?)
            ON CONFLICT(url) DO UPDATE SET
              name=excluded.name,
              selector=excluded.selector,
              enabled=excluded.enabled
            """,
            (name, url, selector, 1 if enabled else 0, created_at),
        )
        self._conn.commit()
        row = self._conn.execute("SELECT id FROM pages WHERE url=?", (url,)).fetchone()
        assert row
        return int(row["id"])

    def disable_pages_not_in_urls(self, keep_urls: set[str]) -> int:
        """Disable pages not present in current config.

        Returns number of rows updated.
        """
        if not keep_urls:
            cur = self._conn.execute("UPDATE pages SET enabled=0")
            self._conn.commit()
            return int(cur.rowcount or 0)

        placeholders = ",".join(["?"] * len(keep_urls))
        cur = self._conn.execute(
            f"UPDATE pages SET enabled=0 WHERE url NOT IN ({placeholders})",
            tuple(sorted(keep_urls)),
        )
        self._conn.commit()
        return int(cur.rowcount or 0)

    def list_pages_with_latest(self) -> list[tuple[PageRow, LatestStatusRow]]:
        rows = self._conn.execute(
            """
            SELECT
              p.id as page_id, p.name, p.url, p.selector, p.enabled, p.created_at,
              s.fetched_at as last_checked_at,
              (SELECT c.changed_at FROM changes c WHERE c.page_id=p.id ORDER BY c.changed_at DESC LIMIT 1) as last_changed_at,
              s.error as last_error,
              s.status_code as last_status_code,
              s.content_hash as latest_hash
            FROM pages p
            LEFT JOIN snapshots s
              ON s.id = (SELECT s2.id FROM snapshots s2 WHERE s2.page_id=p.id ORDER BY s2.fetched_at DESC LIMIT 1)
            ORDER BY p.enabled DESC, p.name ASC;
            """
        ).fetchall()

        out: list[tuple[PageRow, LatestStatusRow]] = []
        for r in rows:
            page = PageRow(
                id=int(r["page_id"]),
                name=str(r["name"]),
                url=str(r["url"]),
                selector=(str(r["selector"]) if r["selector"] is not None else None),
                enabled=int(r["enabled"]),
                created_at=str(r["created_at"]),
            )
            latest = LatestStatusRow(
                page_id=page.id,
                last_checked_at=(str(r["last_checked_at"]) if r["last_checked_at"] is not None else None),
                last_changed_at=(str(r["last_changed_at"]) if r["last_changed_at"] is not None else None),
                last_error=(str(r["last_error"]) if r["last_error"] is not None else None),
                last_status_code=(int(r["last_status_code"]) if r["last_status_code"] is not None else None),
                latest_hash=(str(r["latest_hash"]) if r["latest_hash"] is not None else None),
            )
            out.append((page, latest))
        return out

    def get_latest_snapshot(self, page_id: int) -> sqlite3.Row | None:
        return self._conn.execute(
            "SELECT * FROM snapshots WHERE page_id=? ORDER BY fetched_at DESC LIMIT 1", (page_id,)
        ).fetchone()

    def add_snapshot(
        self,
        *,
        page_id: int,
        fetched_at: str,
        status_code: int | None,
        error: str | None,
        content_hash: str | None,
        content_text: str | None,
    ) -> int:
        cur = self._conn.execute(
            """
            INSERT INTO snapshots(page_id, fetched_at, status_code, error, content_hash, content_text)
            VALUES(?, ?, ?, ?, ?, ?)
            """,
            (page_id, fetched_at, status_code, error, content_hash, content_text),
        )
        self._conn.commit()
        return int(cur.lastrowid)

    def add_change(
        self,
        *,
        page_id: int,
        changed_at: str,
        before_snapshot_id: int,
        after_snapshot_id: int,
        before_hash: str,
        after_hash: str,
    ) -> int:
        cur = self._conn.execute(
            """
            INSERT INTO changes(page_id, changed_at, before_snapshot_id, after_snapshot_id, before_hash, after_hash)
            VALUES(?, ?, ?, ?, ?, ?)
            """,
            (page_id, changed_at, before_snapshot_id, after_snapshot_id, before_hash, after_hash),
        )
        self._conn.commit()
        return int(cur.lastrowid)

    def list_changes(self, page_id: int, limit: int = 50) -> list[ChangeRow]:
        rows = self._conn.execute(
            """
            SELECT id, page_id, changed_at, before_hash, after_hash
            FROM changes
            WHERE page_id=?
            ORDER BY changed_at DESC
            LIMIT ?
            """,
            (page_id, limit),
        ).fetchall()
        return [
            ChangeRow(
                id=int(r["id"]),
                page_id=int(r["page_id"]),
                changed_at=str(r["changed_at"]),
                before_hash=str(r["before_hash"]),
                after_hash=str(r["after_hash"]),
            )
            for r in rows
        ]

    def list_recent_changes(self, limit: int = 50) -> list[ChangeWithPageRow]:
        rows = self._conn.execute(
            """
            SELECT
              c.id as change_id,
              c.page_id,
              p.name as page_name,
              p.url,
              c.changed_at,
              c.before_hash,
              c.after_hash
            FROM changes c
            JOIN pages p ON p.id = c.page_id
            ORDER BY c.changed_at DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()

        return [
            ChangeWithPageRow(
                change_id=int(r["change_id"]),
                page_id=int(r["page_id"]),
                page_name=str(r["page_name"]),
                url=str(r["url"]),
                changed_at=str(r["changed_at"]),
                before_hash=str(r["before_hash"]),
                after_hash=str(r["after_hash"]),
            )
            for r in rows
        ]

    def get_change_snapshots(self, change_id: int) -> tuple[sqlite3.Row, sqlite3.Row]:
        row = self._conn.execute(
            "SELECT before_snapshot_id, after_snapshot_id FROM changes WHERE id=?", (change_id,)
        ).fetchone()
        if not row:
            raise KeyError(f"change_id not found: {change_id}")

        before = self._conn.execute("SELECT * FROM snapshots WHERE id=?", (int(row[0]),)).fetchone()
        after = self._conn.execute("SELECT * FROM snapshots WHERE id=?", (int(row[1]),)).fetchone()
        if not before or not after:
            raise RuntimeError("Snapshots missing for selected change")
        return before, after
