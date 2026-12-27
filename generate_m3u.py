import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

API_BASE = "https://api-v2.chuoichientv.net/v2/matches"
DOMAIN = os.getenv("MATCH_DOMAIN", "nguoitho")
REFERER = os.getenv("STREAM_REFERER", "https://ctv12.nguoithotv.org/")
USER_AGENT = os.getenv(
    "STREAM_UA",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
)

TZ_OFFSET_HOURS = float(os.getenv("TZ_OFFSET_HOURS", "7"))
SHOW_LIVE_SCORE = os.getenv("SHOW_LIVE_SCORE", "1") == "1"
SKIP_TOKENIZED_STREAMS = os.getenv("SKIP_TOKENIZED_STREAMS", "0") == "1"
OUTPUT_FILE = Path(os.getenv("OUTPUT_FILE", "playlists/nguoitho.m3u"))

FINISHED_STATUSES = {
    "ft", "aet", "pen", "finished", "ended", "closed",
    "canc", "cancelled", "pst", "postponed", "abd", "abandoned", "awd", "wo",
}
LIVE_STATUSES = {"live", "1h", "2h", "ht", "et", "p", "inplay"}

SPORT_MAP = {
    "football": ("BÓNG ĐÁ", "⚽"),
    "soccer": ("BÓNG ĐÁ", "⚽"),
    "volleyball": ("BÓNG CHUYỀN", "🏐"),
    "volley": ("BÓNG CHUYỀN", "🏐"),
    "vb": ("BÓNG CHUYỀN", "🏐"),
}


def fetch_json(url: str) -> dict:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Referer": REFERER,
            "Origin": REFERER.rstrip("/"),
            "Accept": "application/json, text/plain, */*",
        },
    )
    with urllib.request.urlopen(req, timeout=25) as resp:
        return json.loads(resp.read().decode("utf-8"))


def fetch_matches_for_type(match_type: str | None) -> list[dict]:
    results = []
    page = 1
    total_pages = 1

    while page <= total_pages:
        params = {"domain": DOMAIN, "page": page, "limit": 50}
        if match_type:
            params["type"] = match_type
        url = f"{API_BASE}?{urllib.parse.urlencode(params)}"

        try:
            data = fetch_json(url)
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, json.JSONDecodeError) as exc:
            print(f"[WARN] type={match_type} page={page} failed: {exc}")
            break

        if not isinstance(data, dict) or not data.get("success"):
            print(f"[WARN] type={match_type} page={page} success=false")
            break

        matches = data.get("matches") or []
        print(f"[INFO] type={match_type} page={page} got={len(matches)}")
        results.extend(matches)

        pagination = data.get("pagination") or {}
        total_pages = int(pagination.get("totalPages") or 1)
        page += 1

    return results


def format_time(iso_str: str | None) -> str:
    if not iso_str:
        return ""
    try:
        dt = datetime.fromisoformat(iso_str.replace("Z", "+00:00"))
        target_dt = dt.astimezone(timezone(timedelta(hours=TZ_OFFSET_HOURS)))
        return target_dt.strftime("%H:%M %d/%m")
    except ValueError:
        return ""


def clean_text(val: str) -> str:
    return re.sub(r"\s+", " ", (val or "").replace('"', "'")).strip()


def pick_blvs(match: dict) -> list[dict]:
    for key in ("blvs_nguoitho", "blvs", "blvs_bonglau"):
        arr = match.get(key)
        if isinstance(arr, list) and arr:
            return arr
    return []


def is_tokenized_url(url: str) -> bool:
    low = url.lower()
    return any(k in low for k in ("wssession=", "wsipsercert=", "token=", "expires=", "sig="))


def build_combined_m3u(matches: list[dict]) -> str:
    lines = [
        "#EXTM3U",
        "#PLAYLIST:Người Thọ TV - Bóng Đá & Bóng Chuyền",
    ]
    seen_entries = set()
    kept_matches = 0
    total_streams = 0

    def sort_key(m: dict):
        sport = (m.get("sport") or "").lower().strip()
        group_order = 0 if sport in {"football", "soccer"} else 1
        st = (m.get("status") or "").lower().strip()
        live_order = 0 if st in LIVE_STATUSES else 1
        return (group_order, live_order, m.get("matchTime") or "")

    for match in sorted(matches, key=sort_key):
        sport = (match.get("sport") or "").lower().strip()
        if sport not in SPORT_MAP:
            continue

        status = (match.get("status") or "").lower().strip()
        if status in FINISHED_STATUSES:
            continue

        group_title, sport_icon = SPORT_MAP[sport]
        is_live = status in LIVE_STATUSES
        is_hot = bool(match.get("isHot"))

        teams = match.get("teams") or {}
        home_obj = teams.get("home") or {}
        away_obj = teams.get("away") or {}
        home = clean_text(home_obj.get("name") or "Home")
        away = clean_text(away_obj.get("name") or "Away")

        logo = (
            home_obj.get("logo")
            or (match.get("league") or {}).get("logo")
            or away_obj.get("logo")
            or ""
        )

        vn_time = format_time(match.get("matchTime"))
        live_dot = "🔴 " if is_live else ""
        hot_icon = " 🔥" if is_hot else ""

        score_txt = ""
        if is_live and SHOW_LIVE_SCORE:
            score = match.get("score") or {}
            score_txt = f" [{score.get('home', 0)}-{score.get('away', 0)}]"

        prefix = f"{live_dot}{vn_time} {sport_icon}{hot_icon}{score_txt}".strip()
        match_id = str(match.get("externalId") or match.get("_id") or "")
        blvs = pick_blvs(match)

        match_has_stream = False
        for blv in blvs:
            blv_name = clean_text(blv.get("name") or blv.get("username") or "BLV")
            streams = blv.get("streams") or []
            for st_item in streams:
                url = (st_item.get("url") or "").strip()
                if not url:
                    continue
                if SKIP_TOKENIZED_STREAMS and is_tokenized_url(url):
                    continue

                label = clean_text(st_item.get("label") or "")
                dedup_key = (match_id, blv_name, label, url)
                if dedup_key in seen_entries:
                    continue
                seen_entries.add(dedup_key)

                blv_tag = f"(BLV {blv_name} {label})".replace(" )", ")") if label else f"(BLV {blv_name})"
                title = clean_text(f"{prefix} {home} vs {away} {blv_tag}")
                tvg_name = clean_text(f"{home} vs {away}")

                lines.append(
                    f'#EXTINF:-1 tvg-id="{match_id}" tvg-name="{tvg_name}" '
                    f'tvg-logo="{logo}" group-title="{group_title}",{title}'
                )
                lines.append(f"#EXTVLCOPT:http-referrer={REFERER}")
                lines.append(f"#EXTVLCOPT:http-user-agent={USER_AGENT}")
                lines.append(url)
                total_streams += 1
                match_has_stream = True

        if match_has_stream:
            kept_matches += 1
            if "manchester united" in f"{home} {away}".lower():
                print(f"[MATCH] Found MU: {home} vs {away} ({vn_time}, status={status})")

    print(f"[SUMMARY] kept_matches={kept_matches}, total_streams={total_streams}")
    return "\n".join(lines) + "\n"


def main() -> None:
    OUTPUT_FILE.parent.mkdir(parents=True, exist_ok=True)

    raw_matches = []
    for t in ("hot", "live", "upcoming", "all", None):
        raw_matches.extend(fetch_matches_for_type(t))

    dedup: dict[str, dict] = {}
    for m in raw_matches:
        key = str(m.get("_id") or m.get("externalId") or id(m))
        if key not in dedup:
            dedup[key] = m

    content = build_combined_m3u(list(dedup.values()))
    OUTPUT_FILE.write_text(content, encoding="utf-8")
    print(f"[OK] Wrote {OUTPUT_FILE} from {len(dedup)} unique matches (TZ_OFFSET_HOURS={TZ_OFFSET_HOURS})")


if __name__ == "__main__":
    main()
