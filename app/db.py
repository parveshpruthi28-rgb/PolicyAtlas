from fastapi import Depends, Request
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.config import Settings
from app.workspace_session import WorkspaceSession
from app.workspaces import get_workspace


def make_engine(settings: Settings):
    return create_engine(
        settings.database_url.get_secret_value(),
        pool_pre_ping=True,
        pool_size=settings.database_pool_size,
        max_overflow=0,
        connect_args={"connect_timeout": 10},
        hide_parameters=True,
    )


def make_session_factory(engine):
    return sessionmaker(bind=engine, expire_on_commit=False)


def get_session(request: Request, workspace=Depends(get_workspace)):
    with WorkspaceSession(
        bind=request.app.state.session_factory.kw["bind"],
        expire_on_commit=False,
        workspace_id=workspace.id,
    ) as session:
        yield session


def get_health_session(request: Request):
    with request.app.state.session_factory() as session:
        yield session
