"""One private register per authenticated user. Login remains in Supabase Auth."""

from dataclasses import dataclass
from typing import Annotated
from uuid import UUID, uuid5

from fastapi import Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from app.auth import current_user
from app.models import DEFAULT_WORKSPACE_ID, Membership, UserProfile, Workspace, now

PERSONAL_WORKSPACE_NAMESPACE = UUID("394f7ba3-4f11-41f3-9d7f-b5645d705342")


def legacy_register_owner(settings):
    if settings.auth_mode == "development":
        return "local-developer"
    if settings.legacy_register_owner_id:
        return settings.legacy_register_owner_id
    if len(settings.allowed_user_ids) == 1:
        return settings.allowed_user_ids[0]
    raise HTTPException(503, "Configure LEGACY_REGISTER_OWNER_ID before enabling workspaces")


def personal_workspace_id(actor, settings):
    # The designated owner keeps the existing register as their default workspace.
    if actor == legacy_register_owner(settings):
        return DEFAULT_WORKSPACE_ID
    return str(uuid5(PERSONAL_WORKSPACE_NAMESPACE, actor))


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
    def lookup():
        with factory() as session:
            return session.execute(
                select(Workspace, Membership.role)
                .join(Membership)
                .where(Workspace.id == personal_id, Membership.user_id == actor)
            ).first()

    # Most requests only need a fresh membership read. Re-provisioning on every
    # read took a write transaction and FOR UPDATE lock on the legacy workspace,
    # serializing otherwise independent API calls across users and views.
    row = lookup()
    if row is None:
        ensure_personal_workspace(factory, settings, actor)
        row = lookup()
    if row is None:
        raise HTTPException(403, "You do not have access to your register")
    workspace, role = row
    if request.method not in {"GET", "HEAD", "OPTIONS"} and role == "viewer":
        raise HTTPException(403, "This register is read-only for your account")
    return WorkspaceAccess(workspace.id, workspace.name, role)


WorkspaceDep = Annotated[WorkspaceAccess, Depends(get_workspace)]


def register_workspace_routes(application):
    # Retain the read endpoint's response shape for existing clients. Creation is
    # automatic; extra workspaces and member management have no public API routes.
    @application.get("/api/v1/workspaces", tags=["workspaces"])
    def own_workspace(workspace: WorkspaceDep):
        return {"items": [{"id": workspace.id, "name": workspace.name, "role": workspace.role}]}
