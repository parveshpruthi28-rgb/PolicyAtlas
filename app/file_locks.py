from sqlalchemy import text
from sqlalchemy.orm import Session

FILE_OPERATION_LOCK = "policyatlas:file-operations"


def lock_file_operations(session: Session, *, exclusive: bool = False):
    function = "pg_advisory_xact_lock" if exclusive else "pg_advisory_xact_lock_shared"
    session.execute(text(f"SELECT {function}(hashtext(:key))"), {"key": FILE_OPERATION_LOCK})
