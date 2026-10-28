"""One-time local authorization. Credentials are saved privately, never printed."""

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path

# Allow the documented direct script invocation before an editable install.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import httpx  # noqa: E402

from app.register_backup import DRIVE_SCOPE, BackupError  # noqa: E402


def private_write(path, content):
    # Replace atomically so an interruption cannot leave a partial refresh token.
    descriptor, temporary = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            stream.write(content)
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def setup_drive(client, root, *, reauthorize=False):
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow

    if "installed" not in client:
        raise BackupError("Download a Desktop app OAuth client JSON, not a service-account key")
    root.mkdir(mode=0o700, exist_ok=True)
    os.chmod(root, 0o700)
    token_path = root / "drive-token.json"
    if token_path.exists() and not reauthorize:
        credentials = Credentials.from_authorized_user_file(token_path, scopes=[DRIVE_SCOPE])
        if credentials.client_id != client["installed"]["client_id"]:
            raise BackupError("Use the same OAuth client as the saved Drive authorization")
        if not credentials.valid:
            credentials.refresh(Request())
    else:
        flow = InstalledAppFlow.from_client_config(client, scopes=[DRIVE_SCOPE])
        credentials = flow.run_local_server(
            port=0, access_type="offline", prompt="consent", timeout_seconds=300
        )
    if not credentials.refresh_token:
        raise BackupError("Google did not supply offline access; repeat authorization with consent")
    # Keep authorization even if folder creation fails; the next invocation resumes.
    private_write(token_path, credentials.to_json())
    headers = {"Authorization": f"Bearer {credentials.token}"}
    folder_path = root / "drive-folder-id.txt"
    if folder_path.exists():
        folder = folder_path.read_text().strip()
        response = httpx.get(
            f"https://www.googleapis.com/drive/v3/files/{folder}",
            headers=headers,
            params={"fields": "id,mimeType,trashed"},
            timeout=30,
        )
        response.raise_for_status()
        if response.json().get(
            "mimeType"
        ) != "application/vnd.google-apps.folder" or response.json().get("trashed"):
            raise BackupError("The saved backup folder is unavailable; restore it in Google Drive")
    else:
        # Recover a folder created just before a previous interrupted local save.
        response = httpx.get(
            "https://www.googleapis.com/drive/v3/files",
            headers=headers,
            params={
                "q": "trashed = false and mimeType = 'application/vnd.google-apps.folder' and appProperties has { key='policyatlas_backup_folder' and value='v1' }",
                "fields": "files(id)",
                "pageSize": 1,
                "orderBy": "createdTime",
            },
            timeout=30,
        )
        response.raise_for_status()
        folders = response.json().get("files", [])
        if folders:
            folder = folders[0]["id"]
        else:
            response = httpx.post(
                "https://www.googleapis.com/drive/v3/files",
                headers=headers,
                params={"fields": "id"},
                json={
                    "name": "PolicyAtlas Backups",
                    "mimeType": "application/vnd.google-apps.folder",
                    "appProperties": {"policyatlas_backup_folder": "v1"},
                },
                timeout=30,
            )
            response.raise_for_status()
            folder = response.json()["id"]
        private_write(folder_path, folder)
    return folder


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--credentials", type=Path, required=True, help="Downloaded Desktop app client JSON"
    )
    parser.add_argument(
        "--reauthorize",
        action="store_true",
        help="Replace expired/revoked authorization; keep the existing backup folder",
    )
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1] / ".backup-secrets"
    try:
        client = json.loads(args.credentials.read_text())
        folder = setup_drive(client, root, reauthorize=args.reauthorize)
        print("Drive setup complete. Folder ID:", folder)
        print("Authorization saved to .backup-secrets/drive-token.json (ignored by Git).")
        print(
            "Set the GitHub secrets using docs/register-backups.md. Do not paste token contents into chat."
        )
        return 0
    except ImportError:
        print(
            'Install the optional helper first: .venv/bin/python -m pip install -e ".[backup]"',
            file=sys.stderr,
        )
        return 1
    except BackupError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except Exception:
        print(
            "Drive setup failed. Check the Desktop client JSON, consent configuration, and Google Drive API. No credentials were logged.",
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
