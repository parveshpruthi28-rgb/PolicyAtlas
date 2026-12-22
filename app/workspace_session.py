"""Request sessions are permanently bound to one authorized workspace.

Filters cover ORM entities, column projections, subqueries, aggregates, and bulk
updates/deletes. Trusted maintenance/backup connections use explicit scope.
"""

from sqlalchemy import delete, event, inspect
from sqlalchemy.orm import Session, with_loader_criteria

from app.models import (
    FamilyHead,
    Import,
    ImportRow,
    ImportSaveJob,
    Policy,
    PolicyChange,
    PolicyMetadata,
    RegisterBackupState,
    RenewalList,
    RenewalListEntry,
    UploadedFile,
    WorkspaceOwned,
)

OWNED_MODELS = (Policy, PolicyMetadata, PolicyChange, UploadedFile, Import, ImportRow, ImportSaveJob, FamilyHead, RegisterBackupState, RenewalList, RenewalListEntry)


class WorkspaceSession(Session):
    def __init__(self, *args, workspace_id: str, **kwargs):
        super().__init__(*args, **kwargs)
        self.workspace_id = workspace_id


@event.listens_for(WorkspaceSession, "do_orm_execute")
def scope_statement(state):
    workspace_id = state.session.workspace_id
    for model in OWNED_MODELS:
        state.statement = state.statement.options(
            with_loader_criteria(
                model,
                lambda entity: entity.workspace_id == workspace_id,
                include_aliases=True,
            )
        )


@event.listens_for(WorkspaceSession, "before_flush")
def scope_writes(session, flush_context, instances):
    for record in session.new | session.dirty | session.deleted:
        if not isinstance(record, WorkspaceOwned):
            raise ValueError(
                "Workspace data sessions cannot modify membership or workspace settings"
            )
        if record in session.new and record.workspace_id is None:
            record.workspace_id = session.workspace_id
        if record.workspace_id != session.workspace_id:
            raise ValueError("Record belongs to a different workspace")
        if record not in session.new and inspect(record).attrs.workspace_id.history.has_changes():
            raise ValueError("Moving records between workspaces is not supported")
    # A head belongs to the selected policy's current, active family. Clear the
    # choice on moves/archives, including imports, so moving/restoring it later
    # cannot silently bring back an old head assignment.
    invalidated = []
    for record in session.dirty:
        state = inspect(record)
        if isinstance(record, PolicyMetadata) and state.attrs.fc_code.history.has_changes():
            invalidated.append(record.policy_number)
        elif (isinstance(record, PolicyMetadata) and record.deleted_at is not None
              and state.attrs.deleted_at.history.has_changes()):
            invalidated.append(record.policy_number)
    if invalidated:
        session.execute(delete(FamilyHead).where(FamilyHead.policy_number.in_(invalidated)))
