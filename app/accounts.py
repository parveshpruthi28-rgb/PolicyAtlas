"""Verified registration, private profiles and server-controlled account approval."""

from datetime import date
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

import httpx
from fastapi import Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert

from app.auth import authenticated_user, current_user
from app.models import UserProfile, now

Status = Literal["pending", "active", "rejected", "disabled"]


def is_account_admin(settings, actor):
    if settings.auth_mode == "development":
        return actor == "local-developer"
    admins = settings.account_admin_user_ids
    if not admins:
        owner = settings.legacy_register_owner_id
        admins = [owner] if owner else settings.allowed_user_ids if len(settings.allowed_user_ids) == 1 else []
    return actor in admins


def account_admin(request: Request, actor: Annotated[str, Depends(current_user)]):
    if not is_account_admin(request.app.state.settings, actor):
        raise HTTPException(403, "Account administrator access required")
    return actor


def verified_signup_user(request, actor):
    """Read confirmation from Auth, never from user-editable signup metadata."""
    settings = request.app.state.settings
    key = settings.supabase_publishable_key.get_secret_value() or settings.supabase_server_key
    if not key:
        raise HTTPException(503, "Account verification is not configured")
    try:
        response = httpx.get(
            f"{settings.supabase_url.rstrip('/')}/auth/v1/user",
            headers={"apikey": key, "Authorization": f"Bearer {request.state.auth_token}"},
            timeout=15,
        )
        if response.status_code in {401, 403}:
            raise HTTPException(401, "Sign in again to verify your account")
        response.raise_for_status()
        user = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise HTTPException(503, "Could not verify your account. Please try again.") from exc
    if not isinstance(user, dict):
        raise HTTPException(503, "Could not verify your account. Please try again.")
    if user.get("id") != actor or not user.get("email") or not user.get("email_confirmed_at") or user.get("is_anonymous"):
        raise HTTPException(403, "Verify your email address before requesting access")
    return user


def profile_response(profile, settings, actor):
    return {**{name: getattr(profile, name) for name in (
        "id", "email", "full_name", "mobile", "agency_name", "date_of_birth", "status",
        "version", "created_at", "updated_at", "reviewed_at", "reviewed_by",
    )}, "is_admin": is_account_admin(settings, actor)}


def ensure_profile(request, actor):
    settings = request.app.state.settings
    claims = getattr(request.state, "auth_claims", {})
    with request.app.state.session_factory() as session:
        existing = session.get(UserProfile, actor)
        if existing is not None and (existing.email or not claims.get("email")):
            return profile_response(existing, settings, actor)
    bootstrap = settings.auth_mode == "development" or actor in settings.allowed_user_ids
    # Existing bootstrapped users are already approved. New registrations must
    # prove email verification with Supabase before entering the approval queue.
    user = claims if bootstrap else verified_signup_user(request, actor)
    metadata = user.get("user_metadata") or {}
    full_name = metadata.get("full_name", "") if isinstance(metadata, dict) else ""
    full_name = full_name.strip()[:200] if isinstance(full_name, str) else ""
    email = user.get("email", "")
    email = email[:320] if isinstance(email, str) else ""
    with request.app.state.session_factory.begin() as session:
        session.execute(insert(UserProfile).values(
            id=actor, email=email, full_name=full_name, status="active" if bootstrap else "pending",
            created_at=now(), updated_at=now(),
        ).on_conflict_do_nothing(index_elements=[UserProfile.id]))
        profile = session.scalar(select(UserProfile).where(UserProfile.id == actor).with_for_update())
        # Hydrate migrated profiles once, without resetting decisions or details.
        if not profile.email and email:
            profile.email = email
            if not profile.full_name:
                profile.full_name = full_name
            profile.updated_at = now()
        return profile_response(profile, settings, actor)


class ProfileUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    full_name: str = Field(min_length=1, max_length=200)
    mobile: str = Field(default="", max_length=40)
    agency_name: str = Field(default="", max_length=200)
    date_of_birth: date | None = None
    expected_version: int = Field(ge=1)

    @field_validator("date_of_birth")
    @classmethod
    def valid_birth_date(cls, value):
        if value and value > now().astimezone(ZoneInfo("Asia/Kolkata")).date():
            raise ValueError("Date of birth cannot be in the future")
        return value


class AccessDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["active", "rejected", "disabled"]
    expected_version: int = Field(ge=1)


def register_account_routes(application):
    @application.get("/api/v1/account", tags=["accounts"])
    def own_profile(request: Request, actor: Annotated[str, Depends(authenticated_user)]):
        return ensure_profile(request, actor)

    @application.patch("/api/v1/account", tags=["accounts"])
    def update_profile(body: ProfileUpdate, request: Request, actor: Annotated[str, Depends(authenticated_user)]):
        ensure_profile(request, actor)
        with request.app.state.session_factory.begin() as session:
            profile = session.scalar(select(UserProfile).where(UserProfile.id == actor).with_for_update())
            if profile.version != body.expected_version:
                raise HTTPException(409, "Your profile changed. Refresh and try again.")
            for name, value in body.model_dump(exclude={"expected_version"}).items():
                setattr(profile, name, value)
            profile.version += 1
            profile.updated_at = now()
            return profile_response(profile, request.app.state.settings, actor)

    @application.get("/api/v1/admin/users", tags=["accounts"])
    def list_users(request: Request, actor: Annotated[str, Depends(account_admin)],
                   status: Status | None = None, offset: int = Query(0, ge=0), limit: int = Query(25, ge=1, le=100)):
        with request.app.state.session_factory() as session:
            predicate = UserProfile.status == status if status else True
            total = session.scalar(select(func.count()).select_from(UserProfile).where(predicate))
            profiles = session.scalars(select(UserProfile).where(predicate).order_by(UserProfile.created_at, UserProfile.id).offset(offset).limit(limit)).all()
            return {"items": [profile_response(p, request.app.state.settings, p.id) for p in profiles],
                    "total": total, "offset": offset, "limit": limit}

    @application.patch("/api/v1/admin/users/{user_id}/access", tags=["accounts"])
    def decide(user_id: str, body: AccessDecision, request: Request, actor: Annotated[str, Depends(account_admin)]):
        settings = request.app.state.settings
        if is_account_admin(settings, user_id):
            raise HTTPException(409, "Administrator access is managed in server configuration")
        with request.app.state.session_factory.begin() as session:
            profile = session.scalar(select(UserProfile).where(UserProfile.id == user_id).with_for_update())
            if profile is None:
                raise HTTPException(404, "User not found")
            if profile.version != body.expected_version:
                raise HTTPException(409, "This user changed. Refresh the list before deciding.")
            if body.status == "active" and (not profile.full_name.strip() or not profile.email):
                raise HTTPException(422, "The user must complete their name and verified email before approval")
            if body.status == "rejected" and profile.status not in {"pending", "rejected"}:
                raise HTTPException(409, "Use Disable access for an active account")
            profile.status = body.status
            profile.reviewed_by = actor
            profile.reviewed_at = now()
            profile.updated_at = now()
            profile.version += 1
            return profile_response(profile, settings, user_id)
