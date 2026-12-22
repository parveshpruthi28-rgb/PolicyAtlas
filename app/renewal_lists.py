"""Saved, workspace-scoped snapshots created from the Due List."""

from datetime import date
from typing import Annotated, Literal

from fastapi import Body, Depends, FastAPI, HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth import current_user
from app.db import get_session
from app.due_list import due_list_options, due_policies
from app.models import Policy, PolicyMetadata, RenewalList, RenewalListEntry, now
from app.services import policy_response
from app.workspaces import WorkspaceDep

SessionDep = Annotated[Session, Depends(get_session)]
UserDep = Annotated[str, Depends(current_user)]
DueOptions = Annotated[dict, Depends(due_list_options)]


class RenewalListCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=80)

    @field_validator("name")
    @classmethod
    def clean_name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Enter a name for the renewal list")
        if "\x00" in value:
            raise ValueError("The list name contains an unsupported character")
        return value


class RenewalListEntryUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal[
        "not_contacted", "reached", "will_pay", "payment_reported",
        "renewal_confirmed", "needs_revival_help", "closed",
    ]
    contact_date: date | None = None
    contact_channel: Literal["call", "whatsapp", "sms", "email", "in_person", "other"] | None = None
    note: str = Field(default="", max_length=500)
    next_follow_up_date: date | None = None


def summary(item: RenewalList) -> dict:
    return {
        "id": item.id,
        "name": item.name,
        "date_from": item.date_from.isoformat(),
        "date_to": item.date_to.isoformat(),
        "policy_count": len(item.policy_numbers),
        "filters": item.filters,
        "created_at": item.created_at.isoformat(),
    }


def register_renewal_list_routes(application: FastAPI):
    @application.get("/api/v1/renewal-lists", tags=["renewal lists"])
    def list_renewal_lists(session: SessionDep, workspace: WorkspaceDep):
        items = session.scalars(
            select(RenewalList)
            .where(RenewalList.workspace_id == workspace.id)
            .order_by(RenewalList.created_at.desc(), RenewalList.id)
        )
        return {"items": [summary(item) for item in items]}

    @application.post("/api/v1/renewal-lists", tags=["renewal lists"])
    def create_renewal_list(
        body: Annotated[RenewalListCreate, Body()],
        options: DueOptions,
        session: SessionDep,
        workspace: WorkspaceDep,
        actor: UserDep,
    ):
        session.connection(execution_options={"isolation_level": "REPEATABLE READ"})
        matching = due_policies(
            session, offset=0, limit=None, allowed_statuses=frozenset({"active", "lapsed"}),
            **options,
        )
        if not matching["items"]:
            raise HTTPException(422, "No due policies match these filters")
        filters = {
            "search": options["search"],
            "mode": options["mode"],
            "agent_code": options["agent_code"],
            "without_agent_code": options["without_agent_code"],
            "include_archived": options["include_archived"],
            "commission_source": options["commission_source"],
            "sort_by": options["sort_by"],
            "descending": options["descending"],
        }
        item = RenewalList(
            workspace_id=workspace.id,
            name=body.name,
            date_from=options["start"],
            date_to=options["end"],
            filters=filters,
            policy_numbers=[policy["values"]["policy_number"] for policy in matching["items"]],
            created_at=now(),
            created_by=actor,
        )
        session.add(item)
        try:
            session.flush()
            for number in item.policy_numbers:
                session.add(RenewalListEntry(
                    workspace_id=workspace.id,
                    list_id=item.id,
                    policy_number=number,
                    status="not_contacted",
                    note="",
                    updated_at=now(),
                    updated_by=actor,
                ))
            session.commit()
        except IntegrityError as exc:
            session.rollback()
            raise HTTPException(409, "A renewal list with this name already exists") from exc
        return summary(item)

    @application.get("/api/v1/renewal-lists/{list_id}", tags=["renewal lists"])
    def get_renewal_list(list_id: str, session: SessionDep, workspace: WorkspaceDep):
        item = session.scalar(
            select(RenewalList).where(
                RenewalList.workspace_id == workspace.id, RenewalList.id == list_id
            )
        )
        if item is None:
            raise HTTPException(404, "Renewal list not found")
        rows = session.execute(
            select(Policy, PolicyMetadata)
            .join(PolicyMetadata, (PolicyMetadata.workspace_id == Policy.workspace_id)
                  & (PolicyMetadata.policy_number == Policy.policy_number))
            .where(
                Policy.workspace_id == workspace.id,
                Policy.policy_number.in_(item.policy_numbers),
            )
        ).all()
        found = {policy.policy_number: policy_response(policy, metadata)
                 for policy, metadata in rows}
        entries = {
            entry.policy_number: entry
            for entry in session.scalars(select(RenewalListEntry).where(
                RenewalListEntry.workspace_id == workspace.id,
                RenewalListEntry.list_id == item.id,
            ))
        }
        ordered = []
        for number in item.policy_numbers:
            if number not in found:
                continue
            entry = entries[number]
            ordered.append({
                **found[number],
                "renewal": {
                    "status": entry.status,
                    "contact_date": entry.contact_date.isoformat() if entry.contact_date else None,
                    "contact_channel": entry.contact_channel,
                    "note": entry.note,
                    "next_follow_up_date": (
                        entry.next_follow_up_date.isoformat() if entry.next_follow_up_date else None
                    ),
                    "updated_at": entry.updated_at.isoformat(),
                },
            })
        missing = [number for number in item.policy_numbers if number not in found]
        return {**summary(item), "items": ordered, "missing_policy_numbers": missing}

    @application.put(
        "/api/v1/renewal-lists/{list_id}/policies/{policy_number}", tags=["renewal lists"]
    )
    def update_renewal_entry(
        list_id: str,
        policy_number: str,
        body: Annotated[RenewalListEntryUpdate, Body()],
        session: SessionDep,
        workspace: WorkspaceDep,
        actor: UserDep,
    ):
        entry = session.get(RenewalListEntry, (workspace.id, list_id, policy_number))
        if entry is None:
            raise HTTPException(404, "Policy is not in this renewal list")
        entry.status = body.status
        entry.contact_date = body.contact_date
        entry.contact_channel = body.contact_channel
        entry.note = body.note.strip()
        entry.next_follow_up_date = body.next_follow_up_date
        entry.updated_at = now()
        entry.updated_by = actor
        session.commit()
        return {
            "policy_number": policy_number,
            "status": entry.status,
            "contact_date": entry.contact_date.isoformat() if entry.contact_date else None,
            "contact_channel": entry.contact_channel,
            "note": entry.note,
            "next_follow_up_date": (
                entry.next_follow_up_date.isoformat() if entry.next_follow_up_date else None
            ),
            "updated_at": entry.updated_at.isoformat(),
        }

    @application.delete("/api/v1/renewal-lists/{list_id}", tags=["renewal lists"])
    def delete_renewal_list(list_id: str, session: SessionDep, workspace: WorkspaceDep):
        item = session.scalar(
            select(RenewalList).where(
                RenewalList.workspace_id == workspace.id, RenewalList.id == list_id
            )
        )
        if item is None:
            raise HTTPException(404, "Renewal list not found")
        session.delete(item)
        session.commit()
        return {"id": list_id, "deleted": True}
