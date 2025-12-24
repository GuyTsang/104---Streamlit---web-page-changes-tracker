# Streamlit Web Page Changes Tracker

A small Streamlit app that regularly checks a list of web pages and tracks changes over time.

## Setup

```bash
pip install -r requirements.txt
```

## Configure pages

Edit `pages.yaml` and add your URLs.

## Run

```bash
streamlit run app.py
```

## Notes

- Snapshots and change history are stored in `data/tracker.sqlite3`.
- "Regular" checking is implemented by a lightweight background thread while the app is running.
  If the app is not running, checks won’t happen.
