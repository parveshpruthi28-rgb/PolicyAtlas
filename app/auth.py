import secrets
from functools import lru_cache

import jwt
from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.access import read_access

bearer = HTTPBearer(auto_error=False)


@lru_cache(maxsize=4)
def jwks_client(url: str):
    return jwt.PyJWKClient(url, timeout=10, cache_jwk_set=True)


def authenticated_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
) -> str:
    settings = request.app.state.settings
    if not credentials or credentials.scheme.lower() != "bearer":
        raise HTTPException(401, "Bearer token required", headers={"WWW-Authenticate": "Bearer"})
    token = credentials.credentials
    if settings.auth_mode == "development":
        if not secrets.compare_digest(token, settings.dev_auth_token.get_secret_value()):
            raise HTTPException(401, "Invalid development token")
        return "local-developer"
    issuer = settings.supabase_url.rstrip("/") + "/auth/v1"
    try:
        algorithm = jwt.get_unverified_header(token).get("alg")
        if algorithm == "HS256" and settings.supabase_jwt_secret.get_secret_value():
            key = settings.supabase_jwt_secret.get_secret_value()
            algorithms = ["HS256"]
        elif algorithm in {"ES256", "RS256"}:
            key = jwks_client(issuer + "/.well-known/jwks.json").get_signing_key_from_jwt(token).key
            algorithms = ["ES256", "RS256"]
        else:
            raise jwt.InvalidTokenError("Unsupported signing algorithm")
        claims = jwt.decode(
            token,
            key,
            algorithms=algorithms,
            audience="authenticated",
            issuer=issuer,
            options={"require": ["exp", "sub", "aud", "iss"]},
        )
    except jwt.PyJWTError as exc:
        raise HTTPException(401, "Invalid or expired login token") from exc
    user_id = claims["sub"]
    if not isinstance(user_id, str) or not user_id or len(user_id) > 200 or claims.get("is_anonymous"):
        raise HTTPException(401, "A registered account is required")
    request.state.auth_claims = claims
    request.state.auth_token = token
    return user_id


def require_approved(settings, user_id: str, status: str | None) -> None:
    if settings.auth_mode == "development":
        return
    if status != "active" and not (status is None and user_id in settings.allowed_user_ids):
        raise HTTPException(403, "This account is not approved for PolicyAtlas")


def current_user(request: Request, user_id: str = Depends(authenticated_user)) -> str:
    settings = request.app.state.settings
    if settings.auth_mode == "development":
        return user_id
    access = read_access(request.app.state.session_factory, settings, user_id)
    require_approved(settings, user_id, access.status)
    # FastAPI reuses this dependency within the request. Never retain permissions
    # across requests: account disabling and membership removal stay immediate.
    request.state.policyatlas_access = access
    return user_id
