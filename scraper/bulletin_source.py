# scraper/bulletin_source.py
"""Community-archive fallback for Visa Bulletin data.

Source: github.com/armanckeser/visa-bulletin-data (code MIT, data CC0).
This is NOT an official source and does not contain bulletin notice text.
"""
import hashlib
import json
import re
from datetime import date, datetime, timezone

import requests

REPO = "armanckeser/visa-bulletin-data"
COMMIT_API = f"https://api.github.com/repos/{REPO}/commits/main"
RAW_URL = "https://raw.githubusercontent.com/{repo}/{sha}/data/visa_bulletin.json"
LICENSE = "CC0-1.0"
TIMEOUT = 15
MAX_BYTES = 10 * 1024 * 1024
HEADERS = {"User-Agent": "visa-bulletin-scraper"}

CHARTS = ("final_action", "dates_for_filing")
COUNTRIES = {"ROW": "ROW", "CN": "China", "IN": "India", "MX": "Mexico", "PH": "Philippines"}
EMPLOYMENT = {
    "EB1": "EB1", "EB2": "EB2", "EB3": "EB3", "EW": "EB3-OW", "EB4": "EB4",
    "EB4_RW": "EB4-R", "EB5_UNRESERVED": "EB5", "EB5_RURAL": "EB5-RURAL",
    # Upstream also uses this label for the combined unreserved row in 2026.
    # Both aliases map to one cell; simultaneous aliases are rejected as duplicates.
    "EB5_UNRESERVED_I5_R5": "EB5",
    "EB5_HIGH_UNEMPLOYMENT": "EB5-HIGH-UNEMPLOYMENT",
    "EB5_INFRASTRUCTURE": "EB5-INFRASTRUCTURE",
}
FAMILY = {"F1": "F1", "F2A": "F2A", "F2B": "F2B", "F3": "F3", "F4": "F4"}
CATEGORY_KIND = {**{c: "employment" for c in EMPLOYMENT}, **{c: "family" for c in FAMILY}}
CATEGORY_NAME = {**EMPLOYMENT, **FAMILY}
EXPECTED_ROWS = len(CHARTS) * len(COUNTRIES) * len(set(CATEGORY_NAME.values()))  # 150

MONTH_RE = re.compile(r"^(\d{4})-(0[1-9]|1[0-2])$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
SHA_RE = re.compile(r"^[0-9a-f]{40}$")
MONTH_NAMES = ["january", "february", "march", "april", "may", "june", "july",
               "august", "september", "october", "november", "december"]


def _get(url, **kwargs):
    try:
        resp = requests.get(url, headers=HEADERS, timeout=TIMEOUT, **kwargs)
        resp.raise_for_status()
        return resp
    except requests.RequestException as exc:
        raise RuntimeError(f"request failed: {url}: {exc}") from exc


def _resolve_commit():
    resp = _get(COMMIT_API)
    try:
        sha = resp.json()["sha"]
    except (ValueError, KeyError, TypeError) as exc:
        raise RuntimeError("unexpected GitHub commit API response") from exc
    if not isinstance(sha, str) or not SHA_RE.match(sha):
        raise RuntimeError(f"invalid commit sha from GitHub: {sha!r}")
    return sha


def _download(url):
    resp = _get(url, stream=True)
    try:
        declared = resp.headers.get("Content-Length")
        if declared and declared.isdigit() and int(declared) > MAX_BYTES:
            raise RuntimeError(f"dataset exceeds {MAX_BYTES} bytes")
        chunks, total = [], 0
        try:
            for chunk in resp.iter_content(chunk_size=65536):
                total += len(chunk)
                if total > MAX_BYTES:
                    raise RuntimeError(f"dataset exceeds {MAX_BYTES} bytes")
                chunks.append(chunk)
        except requests.RequestException as exc:
            raise RuntimeError(f"download failed: {url}: {exc}") from exc
        return b"".join(chunks)
    finally:
        resp.close()


def _shift_month(year, month, delta):
    index = year * 12 + (month - 1) + delta
    return index // 12, index % 12 + 1


def _official_url(month):
    m = MONTH_RE.match(month)
    if not m:
        raise ValueError(f"invalid month: {month!r}")
    year, mon = int(m.group(1)), int(m.group(2))
    fiscal_year = year + 1 if mon >= 10 else year
    return ("https://travel.state.gov/content/travel/en/legal/visa-law0/visa-bulletin/"
            f"{fiscal_year}/visa-bulletin-for-{MONTH_NAMES[mon - 1]}-{year}.html")


def _cutoff(row, where):
    status, raw = row["status"], row["date"]
    if status == "date":
        if not isinstance(raw, str) or not DATE_RE.match(raw):
            raise ValueError(f"{where}: invalid date {raw!r}")
        try:
            date.fromisoformat(raw)
        except ValueError as exc:
            raise ValueError(f"{where}: invalid date {raw!r}") from exc
        return raw
    if status in ("current", "unavailable"):
        if raw != "":
            raise ValueError(f"{where}: status {status!r} must have empty date, got {raw!r}")
        return "Current" if status == "current" else None
    raise ValueError(f"{where}: invalid status {status!r}")


def convert_rows(rows, month, provenance):
    """Pure conversion of dataset rows for one month into the scraper result dict."""
    m = MONTH_RE.match(month) if isinstance(month, str) else None
    if not m:
        raise ValueError(f"invalid month: {month!r}")
    year, mon = int(m.group(1)), int(m.group(2))
    for key in ("repository", "commit", "dataset_url", "sha256", "retrieved_at"):
        if key not in provenance:
            raise ValueError(f"provenance missing {key!r}")

    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise ValueError("dataset rows must be objects")
    cells = {}  # (chart, category, country) -> cutoff
    for row in rows:
        if not isinstance(row, dict) or row.get("bulletin") != month:
            continue
        where = f"{month} {row.get('chart')}/{row.get('category')}/{row.get('country')}"
        for field in ("chart", "kind", "category", "country", "status", "date"):
            if not isinstance(row.get(field), str):
                raise ValueError(f"{where}: field {field!r} missing or not a string")
        if row["chart"] not in CHARTS:
            raise ValueError(f"{where}: unknown chart")
        if row["category"] not in CATEGORY_KIND:
            raise ValueError(f"{where}: unknown category")
        if row["country"] not in COUNTRIES:
            raise ValueError(f"{where}: unknown country")
        if CATEGORY_KIND[row["category"]] != row["kind"]:
            raise ValueError(f"{where}: kind {row['kind']!r} does not match category")
        key = (row["chart"], CATEGORY_NAME[row["category"]], row["country"])
        if key in cells:
            raise ValueError(f"{where}: duplicate row")
        cells[key] = _cutoff(row, where)
    if len(cells) != EXPECTED_ROWS:
        raise ValueError(f"{month}: expected {EXPECTED_ROWS} rows, got {len(cells)}")

    charts = {}
    for chart in CHARTS:
        flat, nested = [], {}
        for name in dict.fromkeys(CATEGORY_NAME.values()):
            for code, country in COUNTRIES.items():
                value = cells[(chart, name, code)]
                flat.append({"category": name, "country": country, "cutoff_date": value})
                nested.setdefault(name, {})[country] = value
        charts[chart] = (flat, nested)

    return {
        "year": year,
        "month": mon,
        "url": _official_url(month),
        "chart_a": charts["final_action"][0],
        "chart_b": charts["dates_for_filing"][0],
        "final_action": charts["final_action"][1],
        "filing": charts["dates_for_filing"][1],
        "notices": [],
        "notices_available": False,
        "source": {
            "type": "community_archive",
            "repository": provenance["repository"],
            "commit": provenance["commit"],
            "dataset_url": provenance["dataset_url"],
            "sha256": provenance["sha256"],
            "retrieved_at": provenance["retrieved_at"],
            "license": LICENSE,
        },
    }


def fetch_archived_bulletins(history):
    """Return up to `history` most recent bulletins (descending), from a pinned commit."""
    if isinstance(history, bool) or not isinstance(history, int) or history < 1:
        raise ValueError("history must be a positive integer")

    sha = _resolve_commit()
    dataset_url = RAW_URL.format(repo=REPO, sha=sha)
    body = _download(dataset_url)
    try:
        rows = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise RuntimeError("dataset is not valid UTF-8 JSON") from exc
    if not isinstance(rows, list):
        raise RuntimeError("dataset JSON is not a list")

    now = datetime.now(timezone.utc)
    ny, nm = _shift_month(now.year, now.month, 1)
    latest_allowed = f"{ny:04d}-{nm:02d}"
    # Discovery only; rows of the selected months are strictly validated in convert_rows.
    available = {r["bulletin"] for r in rows
                 if isinstance(r, dict) and isinstance(r.get("bulletin"), str)
                 and MONTH_RE.match(r["bulletin"])}
    selected = sorted((b for b in available if b <= latest_allowed), reverse=True)[:history]
    if not selected:
        raise RuntimeError("dataset has no bulletin month within the allowed window")
    if selected[0] < f"{now.year:04d}-{now.month:02d}":
        raise RuntimeError(f"community archive is stale: latest bulletin {selected[0]}")

    provenance = {
        "repository": REPO,
        "commit": sha,
        "dataset_url": dataset_url,
        "sha256": hashlib.sha256(body).hexdigest(),
        "retrieved_at": now.isoformat(timespec="seconds"),
    }
    return [convert_rows(rows, month, provenance) for month in selected]
