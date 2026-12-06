"""Atomic file writes and bounded AutoEq HTTP/search/filter sanitization helpers."""

import json
import math
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request

from fs_safety import (
    atomic_write_text as _atomic_write_text,
)
from fs_safety import (
    read_bounded_text,
    trusted_home,
    unlink_non_symlink,
)

AUTOEQ_INDEX_CACHE = trusted_home() / ".local/state/simonez-btquality/autoeq_index.json"
AUTOEQ_INDEX_URL = "https://raw.githubusercontent.com/jaakkopasanen/AutoEq/master/results/INDEX.md"
AUTOEQ_RESULTS_BASE = "https://raw.githubusercontent.com/jaakkopasanen/AutoEq/master/results/"
AUTOEQ_LINE_RE = re.compile(r"^- \[([^\]]+)\]\(\./([^)]+)\)\s+by\s+(.+)$")
AUTOEQ_FILTER_RE = re.compile(r"Filter\s+\d+:\s+ON\s+\w+\s+Fc\s+(\d+)\s+Hz\s+Gain\s+([+-]?\d+(?:\.\d+)?)\s+dB")
AUTOEQ_PARAM_RE = re.compile(r"Filter\s+\d+:\s+ON\s+(PK|LSC|HSC)\s+Fc\s+(\d+(?:\.\d+)?)\s+Hz\s+Gain\s+([+-]?\d+(?:\.\d+)?)\s+dB\s+Q\s+(\d+(?:\.\d+)?)")
FILTER_TYPE_MAP = {
    "PK": "bq_peaking",
    "LSC": "bq_lowshelf",
    "HSC": "bq_highshelf",
}
MAX_AUTOEQ_FILTERS = 32
MIN_FILTER_FREQ = 10.0
MAX_FILTER_FREQ = 24000.0
MIN_FILTER_Q = 0.1
MAX_FILTER_Q = 30.0
MIN_FILTER_GAIN = -15.0
MAX_FILTER_GAIN = 15.0

MAX_INDEX_BYTES = 2 * 1024 * 1024
MAX_PROFILE_BYTES = 128 * 1024
MAX_INDEX_ENTRIES = 20000
MAX_ENTRY_STR_LEN = 256
ALLOWED_AUTOEQ_HOST = "raw.githubusercontent.com"


class _AllowlistedRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Reject redirects outside the AutoEq HTTPS host before following them."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urllib.parse.urljoin(req.full_url, newurl)
        parsed = urllib.parse.urlparse(target)
        if parsed.scheme != "https" or parsed.netloc != ALLOWED_AUTOEQ_HOST:
            raise ValueError("Disallowed AutoEq redirect")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _fetch_bounded_text(url: str, max_bytes: int) -> str:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https" or parsed.netloc != ALLOWED_AUTOEQ_HOST:
        raise ValueError("Disallowed AutoEq URL")
    req = urllib.request.Request(url, headers={"User-Agent": "simonez-btquality/1.0"})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _AllowlistedRedirectHandler())
    with opener.open(req, timeout=10) as resp:
        final_parsed = urllib.parse.urlparse(resp.geturl())
        if final_parsed.scheme != "https" or final_parsed.netloc != ALLOWED_AUTOEQ_HOST:
            raise ValueError("Disallowed AutoEq redirect")
        raw = resp.read(max_bytes + 1)
    if len(raw) > max_bytes:
        raise ValueError("AutoEq response exceeded byte limit")
    return raw.decode("utf-8", errors="replace")


def _sanitize_autoeq_filters(raw_filters: list[dict]) -> list[dict]:
    """Validate and bound AutoEq biquad filters before writing PipeWire config."""
    sanitized: list[dict] = []
    for f in raw_filters:
        if len(sanitized) >= MAX_AUTOEQ_FILTERS:
            break
        if not isinstance(f, dict):
            continue
        ftype = f.get("type", "PK")
        if ftype not in FILTER_TYPE_MAP:
            continue
        try:
            freq = float(f.get("freq", 0.0))
            q_val = float(f.get("q", 0.0))
            gain = float(f.get("gain", 0.0))
        except (TypeError, ValueError):
            continue
        if not (math.isfinite(freq) and math.isfinite(q_val) and math.isfinite(gain)):
            continue
        if not (MIN_FILTER_FREQ <= freq <= MAX_FILTER_FREQ):
            continue
        if not (MIN_FILTER_Q <= q_val <= MAX_FILTER_Q):
            continue
        sanitized.append({
            "type": ftype,
            "freq": round(freq, 3),
            "gain": round(max(MIN_FILTER_GAIN, min(MAX_FILTER_GAIN, gain)), 2),
            "q": round(q_val, 4),
        })
    return sanitized


def _sanitize_index_entries(raw: object) -> list[dict] | None:
    if not isinstance(raw, list):
        return None
    out: list[dict] = []
    for item in raw[:MAX_INDEX_ENTRIES]:
        if not isinstance(item, dict):
            continue
        name = item.get("name")
        path = item.get("path")
        source = item.get("source")
        if not (isinstance(name, str) and isinstance(path, str) and isinstance(source, str)):
            continue
        name_s, path_s, src_s = name.strip(), path.strip(), source.strip()
        if not (1 <= len(name_s) <= MAX_ENTRY_STR_LEN and 1 <= len(path_s) <= MAX_ENTRY_STR_LEN and 1 <= len(src_s) <= MAX_ENTRY_STR_LEN):
            continue
        if ".." in path_s or "://" in path_s or "\\" in path_s or path_s.startswith("/"):
            continue
        out.append({"name": name_s, "path": path_s, "source": src_s})
    return out


def ensure_autoeq_index() -> list[dict]:
    try:
        st = os.lstat(AUTOEQ_INDEX_CACHE)
        age = time.time() - st.st_mtime
        if age < 7 * 86400:
            raw_txt = read_bounded_text(AUTOEQ_INDEX_CACHE, max_bytes=MAX_INDEX_BYTES * 2)
            if raw_txt is not None:
                parsed = _sanitize_index_entries(json.loads(raw_txt))
                if parsed is not None:
                    return parsed
    except (OSError, json.JSONDecodeError, ValueError):
        try:
            unlink_non_symlink(AUTOEQ_INDEX_CACHE)
        except OSError:
            pass

    text = _fetch_bounded_text(AUTOEQ_INDEX_URL, MAX_INDEX_BYTES)

    entries = []
    for line in text.splitlines():
        if len(entries) >= MAX_INDEX_ENTRIES:
            break
        m = AUTOEQ_LINE_RE.match(line.strip())
        if not m:
            continue
        name_s = m.group(1).strip()[:MAX_ENTRY_STR_LEN]
        path_s = m.group(2).strip()[:MAX_ENTRY_STR_LEN]
        src_s = m.group(3).strip()[:MAX_ENTRY_STR_LEN]
        if ".." in path_s or "://" in path_s or "\\" in path_s or path_s.startswith("/"):
            continue
        entries.append({
            "name": name_s,
            "path": path_s,
            "source": src_s,
        })

    _atomic_write_text(AUTOEQ_INDEX_CACHE, json.dumps(entries), mode=0o600)
    return entries


def search_autoeq(query: str, limit: int = 12) -> dict:
    tokens = [t.lower() for t in query.strip().split() if t]
    if not tokens:
        return {"ok": True, "results": []}
    try:
        entries = ensure_autoeq_index()
    except (OSError, urllib.error.URLError, ValueError) as exc:
        return {"ok": False, "results": [], "error": f"AutoEq index fetch failed: {exc}"}

    matches = []
    for e in entries:
        hay = f"{e['name']} {e['source']}".lower()
        if all(t in hay for t in tokens):
            matches.append(e)
            if len(matches) >= limit:
                break
    return {"ok": True, "results": matches, "error": ""}
