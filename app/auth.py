from datetime import datetime, timedelta, timezone
from uuid import UUID

import jwt
from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.config import settings
from app.db import one, pool
from app.errors import APIError

bearer = HTTPBearer(auto_error=False)


def token_for(actor):
    now = datetime.now(timezone.utc)
    return jwt.encode({"sub": str(actor["id"]), "role": actor["role"], "iat": now,
                       "exp": now + timedelta(hours=24), "iss": "tomato-live", "aud": "tomato-api"},
                      settings.jwt_secret, algorithm="HS256")


async def current_actor(credentials: HTTPAuthorizationCredentials = Depends(bearer)):
    try:
        if not credentials:
            raise ValueError()
        claims = jwt.decode(credentials.credentials, settings.jwt_secret, algorithms=["HS256"],
                            issuer="tomato-live", audience="tomato-api",
                            options={"require": ["exp", "iat", "sub", "role"]})
        actor_id = UUID(claims["sub"])
    except (jwt.InvalidTokenError, ValueError, KeyError):
        raise APIError(401, "UNAUTHORIZED", "A valid Bearer token is required")
    async with pool.connection() as conn:
        actor = await one(conn, "SELECT * FROM actors WHERE id=%s", (actor_id,))
    if not actor or actor["role"] != claims["role"]:
        raise APIError(401, "UNAUTHORIZED", "Actor is unavailable")
    actor["stream_expires"] = claims["exp"]
    return actor


def require_role(actor, *roles):
    if actor["role"] not in roles:
        raise APIError(403, "FORBIDDEN", "Your role cannot perform this action")


def authorize_order(actor, order):
    permitted = actor["role"] == "admin" or any(
        actor["role"] == role and actor["id"] == order[field]
        for role, field in [("customer", "customer_id"), ("restaurant", "restaurant_id"), ("rider", "rider_id")]
    )
    if not permitted:
        raise APIError(403, "FORBIDDEN", "This order does not belong to you")
