from fastapi import HTTPException
from sqlalchemy import func, literal

from app.models import Policy


def agency_predicate(agent_code: str | None, without_agent_code: bool):
    if agent_code is not None and without_agent_code:
        raise HTTPException(422, "Choose an agent code or policies without an agent code")
    if without_agent_code:
        return func.btrim(Policy.agent_code, " \t\r\n") == ""
    if agent_code is not None:
        return Policy.agent_code == agent_code
    return literal(True)
