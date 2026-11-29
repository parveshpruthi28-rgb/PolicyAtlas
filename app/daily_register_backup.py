"""Scheduled verified Drive backup of every workspace's policy register."""

import argparse
import json
import os
import re
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert

from app.models import RegisterBackupState, Workspace
from app.policy_register_backup import FORMAT, export_policy_register
from app.register_backup import (
    BackupError,
    environment_engine,
    google_access_token,
    upload_backup_file,
)

DRIVE_FILES = "https://www.googleapis.com/drive/v3/files"
FOLDER_MIME = "application/vnd.google-apps.folder"
TIMEZONE = ZoneInfo("Asia/Kolkata")
FILENAME_PATTERN = r"PolicyAtlas-register-\d{4}-\d{2}-\d{2}T\d{2}-\d{2}-\d{2}Z\.zip"


def drive_id(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", value):
        raise BackupError("Invalid Google Drive ID")
    return value


def drive_files(headers, query):
    files, page = [], None
    while True:
        response = httpx.get(
            DRIVE_FILES,
            headers=headers,
            params={
                "q": query,
                "fields": "nextPageToken,files(id,name,createdTime,appProperties)",
                "pageSize": 1000,
                **({"pageToken": page} if page else {}),
            },
            timeout=30,
        )
        response.raise_for_status()
        payload = response.json()
        files.extend(payload.get("files", []))
        page = payload.get("nextPageToken")
        if not page:
            return files


def ensure_folder(headers, parent_id, identity, name):
    """Reuse app-tagged folders even after display names change; never change sharing."""
    drive_id(parent_id)
    if not re.fullmatch(r"[A-Za-z0-9_-]+", identity):
        raise BackupError("Invalid backup folder identity")
    response = httpx.get(
        f"{DRIVE_FILES}/{parent_id}",
        headers=headers,
        params={"fields": "id,mimeType,trashed"},
        timeout=30,
    )
    response.raise_for_status()
    if response.json().get("mimeType") != FOLDER_MIME or response.json().get("trashed"):
        raise BackupError("Backup parent folder is unavailable")
    files = drive_files(
        headers,
        f"'{parent_id}' in parents and trashed = false and mimeType = '{FOLDER_MIME}' "
        f"and appProperties has {{ key='policyatlas_register_folder' and value='{identity}' }}",
    )
    if len(files) > 1:
        raise BackupError("Duplicate managed backup folders; reconcile them before retrying")
    if files:
        return drive_id(files[0]["id"])
    response = httpx.post(
        DRIVE_FILES,
        headers=headers,
        params={"fields": "id"},
        json={
            "name": name[:200],
            "mimeType": FOLDER_MIME,
            "parents": [parent_id],
            "appProperties": {"policyatlas_register_folder": identity},
        },
        timeout=30,
    )
    response.raise_for_status()
    return drive_id(response.json()["id"])


def daily_retention_candidates(files, workspace_id, protected_id, *, now=None, cadence="daily"):
    if cadence != "daily":
        return periodic_retention_candidates(files, workspace_id, protected_id, cadence=cadence)
    return _daily_retention_candidates(files, workspace_id, protected_id, now=now)


def periodic_retention_candidates(files, workspace_id, protected_id, *, cadence):
    """Keep the newest recovery point per period in a dedicated cadence folder."""
    if cadence not in {"weekly", "monthly"}:
        raise BackupError("Unknown backup cadence")
    points = []
    for item in files:
        properties = item.get("appProperties", {})
        if (properties.get("policyatlas_backup") != FORMAT
                or properties.get("workspace_id") != workspace_id
                or properties.get("cadence") != cadence
                or not re.fullmatch(FILENAME_PATTERN, item.get("name", ""))):
            continue
        timestamp = datetime.fromisoformat(item["createdTime"].replace("Z", "+00:00")).astimezone(TIMEZONE)
        period = timestamp.strftime("%G-%V" if cadence == "weekly" else "%Y-%m")
        points.append((timestamp, drive_id(item["id"]), period))
    keep, periods = {protected_id}, set()
    for _, identity, period in sorted(points, reverse=True):
        if period not in periods and len(periods) < (13 if cadence == "weekly" else 12):
            periods.add(period)
            keep.add(identity)
    return [identity for _, identity, _ in points if identity not in keep]


def _daily_retention_candidates(files, workspace_id, protected_id, *, now=None):
    """Keep one newest backup on each of 30 dates and each of 12 earlier months."""
    now = (now or datetime.now(UTC)).astimezone(TIMEZONE)
    managed = []
    for item in files:
        properties = item.get("appProperties", {})
        if (
            properties.get("policyatlas_backup") != FORMAT
            or properties.get("cadence", "daily") != "daily"
            or properties.get("workspace_id") != workspace_id
            or not re.fullmatch(FILENAME_PATTERN, item.get("name", ""))
        ):
            continue
        timestamp = datetime.fromisoformat(item["createdTime"].replace("Z", "+00:00")).astimezone(
            TIMEZONE
        )
        managed.append((timestamp, drive_id(item["id"])))
    managed.sort(reverse=True)
    keep, days, months = {protected_id}, set(), set()
    for timestamp, identity in managed:
        day, month = timestamp.date(), timestamp.strftime("%Y-%m")
        if day not in days and len(days) < 30:
            days.add(day)
            keep.add(identity)
        if month < now.strftime("%Y-%m") and month not in months and len(months) < 12:
            months.add(month)
            keep.add(identity)
    return [identity for _, identity in managed if identity not in keep]


def prune_daily_backups(headers, folder_id, workspace_id, protected_id, *, cadence="daily"):
    drive_id(folder_id)
    files = drive_files(
        headers,
        f"'{folder_id}' in parents and trashed = false "
        f"and appProperties has {{ key='policyatlas_backup' and value='{FORMAT}' }}",
    )
    candidates = daily_retention_candidates(files, workspace_id, protected_id, cadence=cadence)
    for identity in candidates:
        response = httpx.patch(
            f"{DRIVE_FILES}/{identity}", headers=headers, json={"trashed": True}, timeout=30
        )
        response.raise_for_status()
    return len(candidates)


def record_state(engine, workspace_id, **values):
    with engine.begin() as connection:
        statement = insert(RegisterBackupState).values(workspace_id=workspace_id, **values)
        connection.execute(
            statement.on_conflict_do_update(
                index_elements=[RegisterBackupState.workspace_id], set_=values
            )
        )


def run_daily_backups(engine, token, folder_id, *, retention=True, cadence="daily"):
    if cadence not in {"daily", "weekly", "monthly"}:
        raise BackupError("Unknown backup cadence")
    failures = 0
    # Cross-process lock, in addition to the workflow's concurrency group. Kept
    # on a dedicated connection so export snapshots never share a transaction.
    with engine.connect() as guard:
        if not guard.scalar(
            text("SELECT pg_try_advisory_lock(hashtext('policyatlas:daily-register-backup'))")
        ):
            raise BackupError("A scheduled register backup is already running")
        guard.commit()
        try:
            with engine.connect() as connection:
                connection.execute(text("SET LOCAL row_security = off"))
                workspaces = connection.execute(
                    select(Workspace.id, Workspace.name).order_by(Workspace.id)
                ).all()
            headers, root = None, None
            for workspace_id, name in workspaces:
                attempted = datetime.now(UTC)
                record_state(
                    engine,
                    workspace_id,
                    last_attempt_at=attempted,
                    status="running",
                    error_message=None,
                )
                try:
                    if headers is None:
                        headers = {"Authorization": f"Bearer {google_access_token(token)}"}
                    if root is None:
                        root = ensure_folder(headers, folder_id, "root", "Policy Registers")
                    folder = ensure_folder(headers, root, workspace_id, f"{name} — {workspace_id}")
                    if cadence != "daily":
                        folder = ensure_folder(headers, folder, f"{workspace_id}-{cadence}", cadence.title())
                    content, manifest = export_policy_register(engine, workspace_id)
                    filename = f"PolicyAtlas-register-{attempted:%Y-%m-%dT%H-%M-%SZ}.zip"
                    with tempfile.TemporaryDirectory(
                        prefix="policyatlas-daily-register-"
                    ) as directory:
                        path = Path(directory) / filename
                        path.write_bytes(content)
                        path.chmod(0o600)
                        result = upload_backup_file(
                            path,
                            token,
                            folder,
                            name=filename,
                            properties={"policyatlas_backup": FORMAT, "workspace_id": workspace_id, "cadence": cadence},
                        )
                    record_state(
                        engine,
                        workspace_id,
                        last_attempt_at=attempted,
                        last_success_at=datetime.now(UTC),
                        status="success",
                        error_message=None,
                        drive_file_id=drive_id(result["id"]),
                    )
                    # Prune only after a verified upload. A cleanup failure does
                    # not erase evidence of the successful recovery point.
                    if retention:
                        try:
                            prune_daily_backups(headers, folder, workspace_id, result["id"], **({"cadence": cadence} if cadence != "daily" else {}))
                        except Exception:
                            failures += 1
                            record_state(
                                engine,
                                workspace_id,
                                last_attempt_at=attempted,
                                status="warning",
                                error_message="Backup uploaded successfully, but retention cleanup failed. Check the backup workflow.",
                            )
                            print(
                                f"Workspace {workspace_id}: verified upload; retention cleanup failed",
                                file=sys.stderr,
                            )
                    print(
                        f"Workspace {workspace_id}: verified {manifest['tables']['policies']['rows']} policies"
                    )
                except Exception:
                    failures += 1
                    record_state(
                        engine,
                        workspace_id,
                        last_attempt_at=attempted,
                        status="failed",
                        error_message="Register backup or retention failed. Check the backup workflow and retry.",
                    )
                    print(
                        f"Workspace {workspace_id}: backup job failed; check database access and Drive authorization",
                        file=sys.stderr,
                    )
            return failures
        finally:
            guard.execute(
                text("SELECT pg_advisory_unlock(hashtext('policyatlas:daily-register-backup'))")
            )
            guard.commit()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["run"])
    parser.add_argument("--cadence", choices=["daily", "weekly", "monthly"], default="daily")
    args = parser.parse_args()
    engine = None
    try:
        token = json.loads(os.environ.get("GOOGLE_DRIVE_TOKEN_JSON", "{}"))
        folder_id = drive_id(os.environ.get("GOOGLE_DRIVE_FOLDER_ID", ""))
        # The guard uses one connection while exports/state use a second.
        engine = environment_engine("BACKUP_DATABASE_URL", pool_size=2)
        return (
            1
            if run_daily_backups(
                engine,
                token,
                folder_id,
                cadence=args.cadence,
                retention=os.environ.get(f"REGISTER_{args.cadence.upper()}_RETENTION_ENABLED", "true").lower()
                == "true",
            )
            else 0
        )
    except Exception:
        print(
            "Scheduled register backup failed. Check database/Drive configuration. No credentials or policy values were logged.",
            file=sys.stderr,
        )
        return 1
    finally:
        if engine is not None:
            engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
