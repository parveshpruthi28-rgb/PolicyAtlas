from fastapi import HTTPException
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.orm import Session

from app.file_locks import lock_file_operations
from app.models import Import, ImportRow, PolicyChange, PolicyMetadata, UploadedFile
from app.schemas import DeleteAllFilesRequest
from app.services import POLICY_WRITE_LOCK
from app.storage import FileStorage, StorageError


def delete_all_files(session: Session, storage: FileStorage, request: DeleteAllFilesRequest) -> dict:
    lock_file_operations(session, exclusive=True)
    session.execute(text("SELECT pg_advisory_xact_lock(hashtext(:key))"), {"key": POLICY_WRITE_LOCK})
    session.execute(text(
        "LOCK TABLE uploaded_files, imports, import_rows, policy_metadata, policy_changes "
        "IN SHARE ROW EXCLUSIVE MODE"
    ))
    count = session.scalar(select(func.count()).select_from(UploadedFile))
    if count != request.expected_file_count:
        raise HTTPException(409, {"message": "File count has changed; review all uploads before deleting",
                                  "current_file_count": count})
    keys = session.scalars(select(UploadedFile.storage_path).where(
        UploadedFile.storage_path.is_not(None)
    ).distinct().order_by(UploadedFile.storage_path)).all()
    # Execute DB changes first to catch FK conflicts before removing any PDFs.
    # Keep the transaction open until storage succeeds; preserve audit snapshots.
    metadata = session.execute(update(PolicyMetadata).where(
        PolicyMetadata.last_import_id.is_not(None)
    ).values(last_import_id=None)).rowcount
    changes = session.execute(update(PolicyChange).where(
        PolicyChange.import_id.is_not(None)
    ).values(import_id=None)).rowcount
    rows = session.execute(delete(ImportRow)).rowcount
    imports = session.execute(delete(Import)).rowcount
    files = session.execute(delete(UploadedFile)).rowcount
    try:
        storage.delete_many(keys)
    except StorageError as exc:
        session.rollback()
        raise StorageError(
            "File cleanup did not finish. Upload/import records were retained; some PDFs may "
            "already be removed. Retry with the current file count to finish cleanup."
        ) from exc
    session.commit()
    return {"deleted_files": files, "cleared_storage_paths": len(keys),
            "deleted_imports": imports, "deleted_import_rows": rows,
            "detached_policy_metadata": metadata, "detached_policy_changes": changes}
