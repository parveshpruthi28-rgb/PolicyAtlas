"""Fresh account and private-register permissions, read together per request."""

from dataclasses import dataclass
from uuid import UUID, uuid5

from fastapi import HTTPException
from sqlalchemy import literal, select

from app.models import DEFAULT_WORKSPACE_ID, Membership, UserProfile, Workspace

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
    if actor == legacy_register_owner(settings):
        return DEFAULT_WORKSPACE_ID
    return str(uuid5(PERSONAL_WORKSPACE_NAMESPACE, actor))


@dataclass(frozen=True)
class AccessSnapshot:
    actor: str
    status: str | None
    workspace_id: str | None
    workspace_name: str | None
    role: str | None


def read_access(factory, settings, actor: str) -> AccessSnapshot:
    personal_id = personal_workspace_id(actor, settings)
    # Anchor on the authenticated identity, not a profile/membership: a new
    # bootstrap user must still produce a result without either database row.
    identity = select(literal(actor).label("user_id")).subquery()
    with factory() as session:
        row = session.execute(
            select(UserProfile.status, Workspace.id, Workspace.name, Membership.role)
            .select_from(identity)
            .outerjoin(UserProfile, UserProfile.id == identity.c.user_id)
            .outerjoin(Membership, (Membership.user_id == identity.c.user_id)
                       & (Membership.workspace_id == personal_id))
            .outerjoin(Workspace, Workspace.id == Membership.workspace_id)
        ).one()
    return AccessSnapshot(actor, *row)
