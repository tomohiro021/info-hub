from __future__ import annotations

import json
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from drive_sync import sync_snapshot

JST = ZoneInfo("Asia/Tokyo")


def _local_name(tag: str) -> str:
    return tag.split("}", 1)[-1].lower()


def _parse_published(raw: str | None) -> str | None:
    if not raw:
        return None
    raw = raw.strip()
    try:
        dt = parsedate_to_datetime(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(JST).isoformat()
    except Exception:
        pass
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(JST).isoformat()
    except Exception:
        return raw


def _fetch_feed(url: str, timeout_sec: int, user_agent: str) -> list[dict[str, str | None]]:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": user_agent,
            "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml, */*",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
        xml_bytes = resp.read()

    root = ET.fromstring(xml_bytes)
    entries: list[dict[str, str | None]] = []

    for item in root.iter():
        if _local_name(item.tag) != "item":
            continue
        title = None
        link = None
        published = None
        for child in item:
            name = _local_name(child.tag)
            text = (child.text or "").strip()
            if name == "title" and text:
                title = text
            elif name == "link" and text:
                link = text
            elif name in ("pubdate", "date") and text:
                published = _parse_published(text)
        if title and link:
            entries.append({"title": title, "url": link, "published_at": published})

    if entries:
        return entries

    for entry in root.iter():
        if _local_name(entry.tag) != "entry":
            continue
        title = None
        link = None
        published = None
        for child in entry:
            name = _local_name(child.tag)
            if name == "title" and (child.text or "").strip():
                title = (child.text or "").strip()
            elif name == "link":
                href = child.attrib.get("href", "").strip()
                rel = child.attrib.get("rel", "alternate")
                if href and (rel in ("alternate", "") or link is None):
                    link = href
            elif name in ("updated", "published") and (child.text or "").strip():
                published = _parse_published(child.text)
        if title and link:
            entries.append({"title": title, "url": link, "published_at": published})

    return entries


def main() -> None:
    config_path = Path("config/feeds.json")
    config = json.loads(config_path.read_text(encoding="utf-8-sig"))

    limit = int(config.get("limit_per_category", 10))
    timeout_sec = int(config.get("timeout_sec", 15))
    user_agent = str(config.get("user_agent", "info-hub-bot/1.0"))
    categories: dict[str, list[str]] = config.get("categories", {})

    now_jst = datetime.now(JST)
    snapshot_stamp = now_jst.strftime("%Y%m%d_%H%M")
    snapshot_name = f"snapshot_{snapshot_stamp}.json"

    items: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []

    for category, urls in categories.items():
        seen_urls: set[str] = set()
        cat_items: list[dict[str, Any]] = []

        for url in urls:
            if len(cat_items) >= limit:
                break
            try:
                entries = _fetch_feed(url, timeout_sec=timeout_sec, user_agent=user_agent)
            except Exception as exc:
                errors.append({"category": category, "url": url, "error": str(exc)})
                continue

            for entry in entries:
                entry_url = entry["url"]
                if not entry_url or entry_url in seen_urls:
                    continue
                seen_urls.add(entry_url)
                cat_items.append(
                    {
                        "category": category,
                        "title": entry["title"],
                        "url": entry_url,
                        "source_feed": url,
                        "published_at": entry["published_at"],
                    }
                )
                if len(cat_items) >= limit:
                    break

        items.extend(cat_items)

    payload = {
        "generated_at_jst": now_jst.isoformat(),
        "snapshot_file": snapshot_name,
        "limit_per_category": limit,
        "total_items": len(items),
        "items": items,
        "feed_errors": errors,
    }

    public_dir = Path("public")
    public_dir.mkdir(parents=True, exist_ok=True)
    (public_dir / "snapshot.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    drive_result = sync_snapshot(payload, snapshot_name=snapshot_name)
    print(
        f"Synced {len(items)} items (errors={len(errors)}) "
        f"snapshot_id={drive_result['snapshot_id']} latest_id={drive_result['latest_id']}"
    )


if __name__ == "__main__":
    main()