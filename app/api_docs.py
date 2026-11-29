"""Password-protected hosted API documentation, separate from app login."""

import secrets

from fastapi import Depends, HTTPException
from fastapi.openapi.docs import get_redoc_html, get_swagger_ui_html
from fastapi.security import HTTPBasic, HTTPBasicCredentials

basic = HTTPBasic(auto_error=False)


def register_api_docs(application, settings):
    def authorize(credentials: HTTPBasicCredentials | None = Depends(basic)):
        if settings.auth_mode == "development" and settings.app_env != "production":
            return
        password = settings.api_docs_password.get_secret_value()
        if not password:
            raise HTTPException(404, "Not found")
        valid_user = secrets.compare_digest(
            (credentials.username if credentials else "").encode(), settings.api_docs_username.encode()
        )
        valid_password = secrets.compare_digest(
            (credentials.password if credentials else "").encode(), password.encode()
        )
        if not (valid_user and valid_password):
            raise HTTPException(401, "Documentation login required", headers={"WWW-Authenticate": 'Basic realm="PolicyAtlas documentation"'})

    @application.get("/openapi.json", include_in_schema=False, dependencies=[Depends(authorize)])
    def schema():
        return application.openapi()

    @application.get("/docs", include_in_schema=False, dependencies=[Depends(authorize)])
    def swagger():
        return get_swagger_ui_html(openapi_url="/openapi.json", title="PolicyAtlas API")

    @application.get("/redoc", include_in_schema=False, dependencies=[Depends(authorize)])
    def redoc():
        return get_redoc_html(openapi_url="/openapi.json", title="PolicyAtlas API")
