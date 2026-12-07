"""One private register per authenticated user. Login remains in Supabase Auth."""

from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

from fastapi import Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from app.access import (
    PERSONAL_WORKSPACE_NAMESPACE as PERSONAL_WORKSPACE_NAMESPACE,
    legacy_register_owner,
    personal_workspace_id,
    read_access,
)
from app.auth import current_user, require_approved
from app.models import DEFAULT_WORKSPACE_ID, Membership, UserProfile, Workspace, now


@dataclass(frozen=True)
class WorkspaceAccess:
    id: str
    name: str
    role: str


def initialize_workspaces(factory, settings):
    """One-time adoption of existing data; later allowlist changes grant no membership."""
    with factory.begin() as session:
        session.execute(
            insert(Workspace)
            .values(
                id=DEFAULT_WORKSPACE_ID,
                name="Existing register",
                created_at=now(),
                initialized=False,
            )
            .on_conflict_do_nothing(index_elements=[Workspace.id])
        )
        workspace = session.scalar(
            select(Workspace)
            .where(
                Workspace.id == DEFAULT_WORKSPACE_ID,
            )
            .with_for_update()
        )
        if workspace.initialized:
            return
        owner = legacy_register_owner(settings)
        session.execute(
            insert(UserProfile).values(id=owner, created_at=now(), status="active").on_conflict_do_nothing()
        )
        session.add(Membership(workspace_id=workspace.id, user_id=owner, role="owner"))
        workspace.initialized = True


def ensure_personal_workspace(factory, settings, actor):
    """Provision the user's single register once, including concurrent first requests."""
    initialize_workspaces(factory, settings)
    workspace_id = personal_workspace_id(actor, settings)
    if workspace_id == DEFAULT_WORKSPACE_ID:
        return workspace_id
    with factory.begin() as session:
        session.execute(
            insert(UserProfile).values(id=actor, created_at=now(), status="active").on_conflict_do_nothing()
        )
        session.scalar(select(UserProfile).where(UserProfile.id == actor).with_for_update())
        if session.get(Workspace, workspace_id) is None:
            session.add(Workspace(id=workspace_id, name="My workspace"))
            session.flush()
            session.add(Membership(workspace_id=workspace_id, user_id=actor, role="owner"))
        # Existing access changes are respected; login never regrants removed membership.
    return workspace_id


def get_workspace(request: Request, actor: str = Depends(current_user)) -> WorkspaceAccess:
    factory = request.app.state.session_factory
    settings = request.app.state.settings
    personal_id = personal_workspace_id(actor, settings)
    # Older clients may still send this header. It cannot select another register,
    # even if a membership from the former sharing feature remains in the database.
    selected = request.headers.get("X-Workspace-ID")
    if selected is not None:
        try:
            selected = str(UUID(selected))
        except ValueError:
            raise HTTPException(422, "Invalid workspace ID") from None
        if selected != personal_id:
            raise HTTPException(403, "Only your own register is available")
    access = getattr(request.state, "policyatlas_access", None)
    if access is None or access.actor != actor:
        # Development auth skips the approval dependency's database lookup.
        access = read_access(factory, settings, actor)
    if access.workspace_id is None or access.role is None:
        ensure_personal_workspace(factory, settings, actor)
        access = read_access(factory, settings, actor)
        require_approved(settings, actor, access.status)
    if access.workspace_id is None or access.role is None:
        raise HTTPException(403, "You do not have access to your register")
    role = access.role
    if request.method not in {"GET", "HEAD", "OPTIONS"} and role == "viewer":
        raise HTTPException(403, "This register is read-only for your account")
    return WorkspaceAccess(access.workspace_id, access.workspace_name, role)


WorkspaceDep = Annotated[WorkspaceAccess, Depends(get_workspace)]


def register_workspace_routes(application):
    # Retain the read endpoint's response shape for existing clients. Creation is
    # automatic; extra workspaces and member management have no public API routes.
    @application.get("/api/v1/workspaces", tags=["workspaces"])
    def own_workspace(workspace: WorkspaceDep):
        return {"items": [{"id": workspace.id, "name": workspace.name, "role": workspace.role}]}
