from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import streamlit as st

from tracker.config import PageConfig, load_pages_config, save_pages_config
from tracker.db import TrackerDB
from tracker.diffing import compute_diff_html, compute_unified_diff
from tracker.engine import check_one_page
from tracker.scheduler import BackgroundScheduler


APP_DIR = Path(__file__).resolve().parent
DB_PATH = APP_DIR / "data" / "tracker.sqlite3"
PAGES_YAML = APP_DIR / "pages.yaml"


def _inject_css() -> None:
    st.markdown(
        """
        <style>
          .block-container { padding-top: 2rem; padding-bottom: 2rem; }
          .app-title { font-size: 1.6rem; font-weight: 700; margin: 0 0 0.25rem 0; }
          .app-subtitle { color: rgba(17,24,39,0.75); margin: 0 0 1rem 0; }
          .muted { color: rgba(17,24,39,0.65); }
          .pill {
            display: inline-block;
            padding: 0.15rem 0.55rem;
            border-radius: 999px;
            font-size: 0.8rem;
            border: 1px solid rgba(17,24,39,0.12);
            background: rgba(17,24,39,0.04);
          }
          .pill.ok { border-color: rgba(16,185,129,0.35); background: rgba(16,185,129,0.10); }
          .pill.warn { border-color: rgba(245,158,11,0.35); background: rgba(245,158,11,0.10); }
          .pill.bad { border-color: rgba(239,68,68,0.35); background: rgba(239,68,68,0.10); }
          iframe[title="diff"] { border-radius: 12px; border: 1px solid rgba(17,24,39,0.12); }
        </style>
        """,
        unsafe_allow_html=True,
    )


@st.cache_resource
def get_db() -> TrackerDB:
    return TrackerDB(DB_PATH)


def load_pages() -> list:
    return load_pages_config(PAGES_YAML)


def sync_pages_config_to_db(db: TrackerDB, pages: list[PageConfig]) -> None:
    keep_urls: set[str] = set()
    for p in pages:
        keep_urls.add(p.url)
        db.upsert_page(name=p.name, url=p.url, selector=p.selector, enabled=p.enabled)
    db.disable_pages_not_in_urls(keep_urls)


def pages_to_editor_df(pages: list[PageConfig]) -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "enabled": bool(p.enabled),
                "name": p.name,
                "url": p.url,
                "selector": p.selector or "",
            }
            for p in pages
        ]
    )


def editor_df_to_pages(df: pd.DataFrame) -> list[PageConfig]:
    pages: list[PageConfig] = []
    if df is None or df.empty:
        return pages

    for _, row in df.iterrows():
        url = str(row.get("url") or "").strip()
        if not url:
            continue
        name = str(row.get("name") or url).strip()
        selector = str(row.get("selector") or "").strip() or None
        enabled = bool(row.get("enabled", True))
        pages.append(PageConfig(name=name, url=url, selector=selector, enabled=enabled))
    return pages


@st.cache_resource
def get_scheduler(interval_seconds: int) -> BackgroundScheduler:
    db = get_db()
    sched = BackgroundScheduler(db=db, pages_provider=load_pages, interval_seconds=interval_seconds)
    return sched


def main() -> None:
    st.set_page_config(page_title="Web Page Changes Tracker", page_icon="🕵️", layout="wide")
    _inject_css()

    st.markdown('<div class="app-title">Web Page Changes Tracker</div>', unsafe_allow_html=True)
    st.markdown(
        '<div class="app-subtitle">Tracks text changes on your configured pages and keeps a history with before/after diffs.</div>',
        unsafe_allow_html=True,
    )

    db = get_db()

    # Keep DB pages list aligned with current config (even before first check).
    try:
        sync_pages_config_to_db(db, load_pages())
    except Exception:
        # If config is malformed or unreadable, the UI editor below will guide recovery.
        pass

    with st.sidebar:
        st.subheader("Settings")
        interval_min = st.number_input("Check interval (minutes)", min_value=1, max_value=720, value=10, step=1)
        interval_seconds = int(interval_min) * 60

        st.caption("Checks run while the app is open.")

        sched = get_scheduler(interval_seconds)

        c1, c2, c3 = st.columns(3)
        with c1:
            if st.button("Start", width="stretch"):
                sched.start()
        with c2:
            if st.button("Stop", width="stretch"):
                sched.stop()
        with c3:
            if st.button("Check now", width="stretch"):
                pages = load_pages()
                changed = 0
                errored = 0
                with st.spinner("Checking pages..."):
                    for p in pages:
                        out = check_one_page(db, p)
                        if out.changed:
                            changed += 1
                        if out.error:
                            errored += 1
                st.success(f"Done. Changes: {changed}. Errors: {errored}.")

        state = sched.state
        st.markdown("---")
        st.write("Scheduler")
        st.write(f"Status: {'Running' if state.is_running else 'Stopped'}")
        if state.last_error:
            st.error(state.last_error)

        st.markdown("---")
        st.subheader("Pages")
        st.caption(
            "Edit tracked pages here. On Streamlit hosting, file changes may not persist across redeploys."
        )

        with st.expander("Edit tracked pages", expanded=False):
            try:
                current_pages = load_pages()
            except Exception as e:  # noqa: BLE001
                st.error(f"Could not read pages.yaml: {e}")
                current_pages = []

            base_df = pages_to_editor_df(current_pages)
            if base_df.empty:
                base_df = pd.DataFrame([{"enabled": True, "name": "", "url": "", "selector": ""}])

            edited_df = st.data_editor(
                base_df,
                num_rows="dynamic",
                width="stretch",
                hide_index=True,
                column_config={
                    "enabled": st.column_config.CheckboxColumn("Enabled"),
                    "name": st.column_config.TextColumn("Name"),
                    "url": st.column_config.TextColumn("URL"),
                    "selector": st.column_config.TextColumn("CSS selector (optional)"),
                },
            )

            c1, c2 = st.columns(2)
            with c1:
                if st.button("Save pages", width="stretch"):
                    pages = editor_df_to_pages(edited_df)
                    urls = [p.url for p in pages]
                    dupes = {u for u in urls if urls.count(u) > 1}
                    if dupes:
                        st.error(f"Duplicate URL(s) not allowed: {', '.join(sorted(dupes))}")
                    elif not pages:
                        st.error("Please add at least one valid URL.")
                    else:
                        save_pages_config(PAGES_YAML, pages)
                        sync_pages_config_to_db(db, pages)
                        st.success("Saved pages.yaml and synced pages list.")
                        st.rerun()

            with c2:
                if st.button("Reload from file", width="stretch"):
                    st.rerun()

    pages_latest = db.list_pages_with_latest()
    if not pages_latest:
        st.info("No pages in the database yet. Click ‘Check now’ to create the first snapshots.")
        return

    # --- Alert wall ---
    recent_changes = db.list_recent_changes(limit=50)
    if "last_seen_change_id" not in st.session_state:
        st.session_state.last_seen_change_id = 0

    new_changes = [c for c in recent_changes if c.change_id > int(st.session_state.last_seen_change_id)]
    now_utc = datetime.now(timezone.utc)
    last_24h = now_utc - timedelta(hours=24)
    last_7d = now_utc - timedelta(days=7)

    def _iso_to_dt(iso: str) -> datetime | None:
        try:
            return datetime.fromisoformat(iso)
        except Exception:
            return None

    changes_24h = 0
    changes_7d = 0
    for c in recent_changes:
        dt = _iso_to_dt(c.changed_at)
        if not dt:
            continue
        if dt >= last_24h:
            changes_24h += 1
        if dt >= last_7d:
            changes_7d += 1

    with st.container(border=True):
        st.subheader("Alerts")
        c1, c2, c3, c4 = st.columns([0.22, 0.18, 0.18, 0.42])
        with c1:
            st.metric("New changes", len(new_changes))
        with c2:
            st.metric("Last 24h", changes_24h)
        with c3:
            st.metric("Last 7d", changes_7d)
        with c4:
            if new_changes:
                st.error("Changes detected. Review the latest updates below.")
            else:
                st.success("No new changes since you last viewed.")

        if recent_changes:
            alert_df = pd.DataFrame(
                [
                    {
                        "changed_at": c.changed_at,
                        "page": c.page_name,
                        "url": c.url,
                        "change_id": c.change_id,
                        "page_id": c.page_id,
                    }
                    for c in recent_changes
                ]
            )
            st.dataframe(
                alert_df[["changed_at", "page", "url"]],
                width="stretch",
                hide_index=True,
            )

            labels = {
                c.change_id: f"{c.changed_at}  |  {c.page_name}  |  {c.before_hash[:8]} → {c.after_hash[:8]}"
                for c in recent_changes
            }
            selected_alert_change_id = st.selectbox(
                "Open an alert",
                options=[c.change_id for c in recent_changes],
                format_func=lambda cid: labels[int(cid)],
            )
            b1, b2 = st.columns(2)
            with b1:
                if st.button("Open selected change", width="stretch"):
                    picked = next(c for c in recent_changes if c.change_id == int(selected_alert_change_id))
                    st.session_state.selected_page_id = int(picked.page_id)
                    st.session_state.selected_change_id = int(picked.change_id)
                    st.session_state.last_seen_change_id = max(
                        int(st.session_state.last_seen_change_id), int(picked.change_id)
                    )
                    st.rerun()
            with b2:
                if st.button("Mark all as seen", width="stretch"):
                    st.session_state.last_seen_change_id = max(
                        [c.change_id for c in recent_changes], default=int(st.session_state.last_seen_change_id)
                    )
                    st.rerun()
        else:
            st.info("No change events recorded yet.")

    left, right = st.columns([0.46, 0.54], gap="large")

    with left:
        st.subheader("Monitored pages")

        pages_by_id = {p.id: (p, latest) for p, latest in pages_latest}
        page_id_options = list(pages_by_id.keys())
        default_page_id = page_id_options[0]
        if "selected_page_id" in st.session_state and st.session_state.selected_page_id in pages_by_id:
            default_page_id = int(st.session_state.selected_page_id)

        selected_page_id = st.selectbox(
            "Select a page",
            options=page_id_options,
            index=page_id_options.index(default_page_id),
            format_func=lambda pid: pages_by_id[int(pid)][0].name,
            key="selected_page_id",
        )
        page, latest = pages_by_id[int(selected_page_id)]

        c1, c2, c3, c4 = st.columns([0.18, 0.22, 0.30, 0.30])
        with c1:
            st.markdown(f"<span class='pill {'ok' if page.enabled else 'bad'}'>{'Enabled' if page.enabled else 'Disabled'}</span>", unsafe_allow_html=True)
        with c2:
            code = latest.last_status_code
            if code is None:
                st.markdown("<span class='pill warn'>No status</span>", unsafe_allow_html=True)
            elif 200 <= code < 400:
                st.markdown(f"<span class='pill ok'>HTTP {code}</span>", unsafe_allow_html=True)
            else:
                st.markdown(f"<span class='pill bad'>HTTP {code}</span>", unsafe_allow_html=True)
        with c3:
            st.caption("Last checked")
            st.write(latest.last_checked_at or "—")
        with c4:
            st.caption("Last changed")
            st.write(latest.last_changed_at or "—")

        st.write("URL")
        st.write(page.url)
        if page.selector:
            st.caption("Tracking selector")
            st.code(page.selector, language="text")

        if latest.last_error:
            st.error(latest.last_error)

        st.markdown("---")
        st.subheader("Change history")
        changes = db.list_changes(page.id, limit=100)
        if not changes:
            st.info("No changes recorded yet for this page.")
        else:
            change_labels = {c.id: f"{c.changed_at}  |  {c.before_hash[:8]} → {c.after_hash[:8]}" for c in changes}
            change_ids = [c.id for c in changes]
            default_change_id = change_ids[0]
            if "selected_change_id" in st.session_state and st.session_state.selected_change_id in change_labels:
                default_change_id = int(st.session_state.selected_change_id)

            selected_change_id = st.selectbox(
                "Select a change",
                options=change_ids,
                index=change_ids.index(default_change_id),
                format_func=lambda cid: change_labels[int(cid)],
                key="selected_change_id",
            )
            selected_change = next(c for c in changes if c.id == int(selected_change_id))

    with right:
        st.subheader("Before vs After")

        if "selected_change" not in locals():
            st.info("Select a change to view the diff.")
            return

        before_snap, after_snap = db.get_change_snapshots(selected_change.id)
        before_text = (before_snap["content_text"] or "")
        after_text = (after_snap["content_text"] or "")

        view = st.radio("View", ["Side-by-side (HTML)", "Unified (text)"], horizontal=True)

        if view == "Side-by-side (HTML)":
            html = compute_diff_html(before_text, after_text)
            # Put the HTML diff inside an iframe-like component
            st.components.v1.html(html, height=700, scrolling=True)
        else:
            diff = compute_unified_diff(before_text, after_text)
            st.code(diff or "(no diff)", language="diff")


if __name__ == "__main__":
    main()
