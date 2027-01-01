from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def sync_snapshot(payload: dict[str, Any], snapshot_name: str) -> dict[str, str]:
    out_dir = Path("snapshots")
    out_dir.mkdir(parents=True, exist_ok=True)

    snap_path = out_dir / snapshot_name
    latest_path = out_dir / "snapshot_latest.json"

    serialized = json.dumps(payload, ensure_ascii=False, indent=2)
    snap_path.write_text(serialized, encoding="utf-8")
    latest_path.write_text(serialized, encoding="utf-8")

    return {
        "snapshot_path": str(snap_path),
        "latest_path": str(latest_path),
    }