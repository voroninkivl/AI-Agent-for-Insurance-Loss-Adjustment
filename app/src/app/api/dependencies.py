from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from src.app.core.security import TokenError, decode_access_token
from src.app.models.models import SystemUser
from src.app.services import db_ops


bearer_scheme = HTTPBearer(auto_error=False)


def auth_error(detail: str = "Not authenticated") -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


async def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
) -> SystemUser:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise auth_error()

    try:
        payload = decode_access_token(credentials.credentials)
    except TokenError as exc:
        raise auth_error(str(exc)) from exc

    user = await db_ops.get_user(payload["sub"])
    if user is None or not user.is_active:
        raise auth_error("User is inactive or no longer exists")
    return user
