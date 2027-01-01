import json
import os
from io import BytesIO
from typing import Any

from google.oauth2 import service_account
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseUpload

SCOPES = ["https://www.googleapis.com/auth/drive.file"]


def _build_drive_service():
    folder_id = os.environ.get("GDRIVE_FOLDER_ID", "").strip()
    sa_raw = os.environ.get("GDRIVE_SERVICE_ACCOUNT_JSON", "").strip()
    if not folder_id or not sa_raw:
        raise RuntimeError("Missing GDRIVE_FOLDER_ID or GDRIVE_SERVICE_ACCOUNT_JSON")

    sa_info = json.loads(sa_raw)
    creds = service_account.Credentials.from_service_account_info(sa_info, scopes=SCOPES)
    service = build("drive", "v3", credentials=creds, cache_discovery=False)
    return service, folder_id


def _find_file_id(service, folder_id: str, filename: str) -> str | None:
    safe_name = filename.replace("'", "\\'")
    query = (
        f"'{folder_id}' in parents and name = '{safe_name}' "
        "and mimeType != 'application/vnd.google-apps.folder' and trashed = false"
    )
    res = (
        service.files()
        .list(q=query, spaces="drive", fields="files(id, name)", pageSize=1)
        .execute()
    )
    files = res.get("files", [])
    return files[0]["id"] if files else None


def _upload_json(service, folder_id: str, filename: str, payload: dict[str, Any], overwrite: bool) -> str:
    raw_bytes = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
    media = MediaIoBaseUpload(BytesIO(raw_bytes), mimetype="application/json", resumable=False)

    existing_id = _find_file_id(service, folder_id, filename) if overwrite else None
    if existing_id:
        updated = (
            service.files()
            .update(fileId=existing_id, media_body=media, fields="id, name")
            .execute()
        )
        return updated["id"]

    metadata = {"name": filename, "parents": [folder_id], "mimeType": "application/json"}
    created = (
        service.files()
        .create(body=metadata, media_body=media, fields="id, name")
        .execute()
    )
    return created["id"]


def sync_snapshot(payload: dict[str, Any], snapshot_name: str) -> dict[str, str]:
    service, folder_id = _build_drive_service()
    snap_id = _upload_json(service, folder_id, snapshot_name, payload, overwrite=False)
    latest_id = _upload_json(service, folder_id, "snapshot_latest.json", payload, overwrite=True)
    return {"snapshot_id": snap_id, "latest_id": latest_id}