import secrets
from functools import lru_cache

import jwt
from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

bearer = HTTPBearer(auto_error=False)


@lru_cache(maxsize=4)
def jwks_client(url: str):
    return jwt.PyJWKClient(url, timeout=10, cache_jwk_set=True)


def current_user(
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
    if user_id not in settings.allowed_user_ids:
        raise HTTPException(403, "This account is not approved for PolicyAtlas")
    return user_id
