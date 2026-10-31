"""Workspace membership and owner-managed access. Login remains in Supabase Auth."""

from dataclasses import dataclass
from typing import Annotated, Literal
from uuid import UUID, uuid5

from fastapi import Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator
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
            insert(UserProfile).values(id=owner, created_at=now()).on_conflict_do_nothing()
        )
        session.add(Membership(workspace_id=workspace.id, user_id=owner, role="owner"))
        workspace.initialized = True


def ensure_personal_workspace(factory, settings, actor):
    """Provision once, including concurrent first requests and users invited before login."""
    initialize_workspaces(factory, settings)
    workspace_id = personal_workspace_id(actor, settings)
    if workspace_id == DEFAULT_WORKSPACE_ID:
        return workspace_id
    with factory.begin() as session:
        session.execute(
            insert(UserProfile).values(id=actor, created_at=now()).on_conflict_do_nothing()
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
    personal_id = ensure_personal_workspace(factory, request.app.state.settings, actor)
    with factory() as session:
        query = (
            select(Workspace, Membership.role).join(Membership).where(Membership.user_id == actor)
        )
        selected = request.headers.get("X-Workspace-ID")
        if selected is not None:
            try:
                selected = str(UUID(selected))
            except ValueError:
                raise HTTPException(422, "Invalid workspace ID") from None
            query = query.where(Workspace.id == selected)
        rows = session.execute(query.order_by(Workspace.created_at, Workspace.id)).all()
        if not rows:
            raise HTTPException(403, "You do not have access to this workspace")
        if selected is None:
            personal = [row for row in rows if row[0].id == personal_id]
            if personal:
                rows = personal
        if selected is None and len(rows) != 1:
            raise HTTPException(400, "Select a workspace using X-Workspace-ID")
        workspace, role = rows[0]
        if request.method not in {"GET", "HEAD", "OPTIONS"} and role == "viewer":
            raise HTTPException(403, "This workspace is read-only for your account")
        return WorkspaceAccess(workspace.id, workspace.name, role)


WorkspaceDep = Annotated[WorkspaceAccess, Depends(get_workspace)]


class WorkspaceCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=100)

    @field_validator("name")
    @classmethod
    def clean_name(cls, value):
        if not value.strip():
            raise ValueError("Enter a workspace name")
        return value.strip()


class MemberWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    user_id: str = Field(min_length=1, max_length=200)
    role: Literal["owner", "editor", "viewer"]


def register_workspace_routes(application):
    @application.get("/api/v1/workspaces", tags=["workspaces"])
    def list_workspaces(request: Request, actor: str = Depends(current_user)):
        factory = request.app.state.session_factory
        personal_id = ensure_personal_workspace(factory, request.app.state.settings, actor)
        with factory() as session:
            rows = session.execute(
                select(Workspace, Membership.role)
                .join(Membership)
                .where(
                    Membership.user_id == actor,
                )
                .order_by((Workspace.id != personal_id), Workspace.created_at, Workspace.id)
            )
            return {
                "items": [
                    {"id": workspace.id, "name": workspace.name, "role": role}
                    for workspace, role in rows
                ]
            }

    @application.post("/api/v1/workspaces", status_code=201, tags=["workspaces"])
    def create_workspace(
        body: WorkspaceCreate, request: Request, actor: str = Depends(current_user)
    ):
        initialize_workspaces(request.app.state.session_factory, request.app.state.settings)
        with request.app.state.session_factory.begin() as session:
            session.execute(
                insert(UserProfile).values(id=actor, created_at=now()).on_conflict_do_nothing()
            )
            workspace = Workspace(name=body.name)
            session.add(workspace)
            session.flush()
            session.add(Membership(workspace_id=workspace.id, user_id=actor, role="owner"))
            return {"id": workspace.id, "name": workspace.name, "role": "owner"}

    @application.get("/api/v1/workspace-members", tags=["workspaces"])
    def list_members(request: Request, workspace: WorkspaceDep):
        if workspace.role != "owner":
            raise HTTPException(403, "Only workspace owners can manage members")
        with request.app.state.session_factory() as session:
            members = session.scalars(
                select(Membership)
                .where(
                    Membership.workspace_id == workspace.id,
                )
                .order_by(Membership.user_id)
            ).all()
            return {
                "items": [{"user_id": member.user_id, "role": member.role} for member in members]
            }

    @application.post("/api/v1/workspace-members", tags=["workspaces"])
    def set_member(body: MemberWrite, request: Request, workspace: WorkspaceDep):
        if workspace.role != "owner":
            raise HTTPException(403, "Only workspace owners can manage members")
        allowed = request.app.state.settings.allowed_user_ids
        if request.app.state.settings.auth_mode == "development":
            allowed = ["local-developer"]
        if body.user_id not in allowed:
            raise HTTPException(422, "Member must be an approved application user ID")
        with request.app.state.session_factory.begin() as session:
            session.scalar(select(Workspace).where(Workspace.id == workspace.id).with_for_update())
            member = session.get(Membership, (workspace.id, body.user_id))
            if member and member.role == "owner" and body.role != "owner":
                owners = session.scalars(
                    select(Membership.user_id).where(
                        Membership.workspace_id == workspace.id,
                        Membership.role == "owner",
                    )
                ).all()
                if len(owners) == 1:
                    raise HTTPException(409, "A workspace must retain at least one owner")
            session.execute(
                insert(UserProfile)
                .values(id=body.user_id, created_at=now())
                .on_conflict_do_nothing()
            )
            if member:
                member.role = body.role
            else:
                session.add(
                    Membership(workspace_id=workspace.id, user_id=body.user_id, role=body.role)
                )
        return {"user_id": body.user_id, "role": body.role}

    @application.delete("/api/v1/workspace-members/{user_id}", tags=["workspaces"])
    def remove_member(user_id: str, request: Request, workspace: WorkspaceDep):
        if workspace.role != "owner":
            raise HTTPException(403, "Only workspace owners can manage members")
        with request.app.state.session_factory.begin() as session:
            session.scalar(select(Workspace).where(Workspace.id == workspace.id).with_for_update())
            member = session.get(Membership, (workspace.id, user_id))
            if not member:
                raise HTTPException(404, "Member not found")
            if member.role == "owner":
                owners = session.scalars(
                    select(Membership.user_id).where(
                        Membership.workspace_id == workspace.id,
                        Membership.role == "owner",
                    )
                ).all()
                if len(owners) == 1:
                    raise HTTPException(409, "A workspace must retain at least one owner")
            session.delete(member)
        return {"removed": True}
