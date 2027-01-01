import json
from pathlib import Path
from drive_sync import sync_snapshot

def main() -> None:
    feeds_path = Path("config/feeds.json")
    config = json.loads(feeds_path.read_text(encoding="utf-8-sig"))
    limit = config.get("limit_per_category", 10)
    items = []
    for category in config.get("categories", {}):
        items.extend({"category": category, "title": f"placeholder-{i}"} for i in range(limit))
    Path("public").mkdir(parents=True, exist_ok=True)
    Path("public/snapshot.json").write_text(json.dumps({"items": items}, ensure_ascii=False, indent=2), encoding="utf-8")
    sync_snapshot({"items": items})

if __name__ == "__main__":
    main()

