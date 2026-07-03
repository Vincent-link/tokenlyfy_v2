"""JWT 邮箱注册/登录与 Google ID Token 校验。"""

from __future__ import annotations

import os
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional

from starlette.requests import Request

from .auth_store import AuthStore, AuthUser

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _jwt_secret() -> str:
    secret = os.getenv("JWT_SECRET", "").strip()
    if not secret:
        secret = "dev-insecure-change-me"
    return secret


def _jwt_expire_minutes() -> int:
    raw = os.getenv("JWT_EXPIRE_MINUTES", "10080").strip()
    try:
        return max(5, int(raw))
    except ValueError:
        return 10080


def _password_context():
    from passlib.context import CryptContext

    return CryptContext(schemes=["bcrypt"], deprecated="auto")


def hash_password(password: str) -> str:
    return _password_context().hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    return _password_context().verify(password, password_hash)


def create_access_token(user: AuthUser) -> str:
    from jose import jwt

    now = datetime.now(timezone.utc)
    payload = {
        "sub": user.id,
        "email": user.email,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=_jwt_expire_minutes())).timestamp()),
    }
    return jwt.encode(payload, _jwt_secret(), algorithm="HS256")


def decode_access_token(token: str) -> Optional[Dict[str, Any]]:
    from jose import JWTError, jwt

    try:
        payload = jwt.decode(token, _jwt_secret(), algorithms=["HS256"])
        if not payload.get("sub"):
            return None
        return payload
    except JWTError:
        return None


def user_from_bearer(authorization: Optional[str], store: AuthStore) -> Optional[AuthUser]:
    if not authorization:
        return None
    parts = authorization.split(None, 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return None
    payload = decode_access_token(parts[1].strip())
    if not payload:
        return None
    return store.get_by_id(str(payload["sub"]))


def verify_google_id_token(id_token: str) -> Dict[str, str]:
    client_id = os.getenv("GOOGLE_CLIENT_ID", "").strip()
    if not client_id:
        if os.getenv("AUTH_DEV_MOCK_GOOGLE", "").lower() in ("1", "true", "yes"):
            return _mock_google_claims(id_token)
        raise ValueError("未配置 GOOGLE_CLIENT_ID")
    from google.auth.transport import requests as google_requests
    from google.oauth2 import id_token as google_id_token

    info = google_id_token.verify_oauth2_token(
        id_token, google_requests.Request(), client_id
    )
    email = str(info.get("email", "")).strip()
    sub = str(info.get("sub", "")).strip()
    if not email or not sub:
        raise ValueError("Google token 缺少 email 或 sub")
    if info.get("email_verified") is False:
        raise ValueError("Google 邮箱未验证")
    return {"email": email, "sub": sub}


def _mock_google_claims(id_token: str) -> Dict[str, str]:
    """开发模式：id_token 形如 mock:email@example.com"""
    raw = id_token.strip()
    if raw.startswith("mock:"):
        email = raw[5:].strip().lower()
    elif "@" in raw:
        email = raw.lower()
    else:
        raise ValueError("AUTH_DEV_MOCK_GOOGLE 下请使用 mock:user@example.com 或含 @ 的字符串")
    if not _EMAIL_RE.match(email):
        raise ValueError("无效的 mock Google 邮箱")
    return {"email": email, "sub": "mock_" + email.replace("@", "_at_")}


def validate_email_password(email: str, password: str) -> Optional[str]:
    if not _EMAIL_RE.match(email.strip()):
        return "邮箱格式无效"
    if len(password) < 8:
        return "密码至少 8 位"
    return None


def mount_auth_routes(app: Any, store: Optional[AuthStore] = None) -> AuthStore:
    """在 FastAPI app 上注册 /auth/* 路由。"""
    from fastapi import Header
    from fastapi.responses import JSONResponse

    auth_store = store or AuthStore()

    def _user_response(user: AuthUser, status: int = 200):
        token = create_access_token(user)
        body = {
            "ok": True,
            "access_token": token,
            "token_type": "bearer",
            "user": auth_store.public_dict(user),
        }
        return JSONResponse(status_code=status, content=body)

    @app.post("/auth/register")
    async def auth_register(request: Request):
        try:
            body = await request.json()
        except Exception:
            body = {}
        email = str(body.get("email", "")).strip()
        password = str(body.get("password", ""))
        err = validate_email_password(email, password)
        if err:
            return JSONResponse(status_code=400, content={"ok": False, "error": err})
        if auth_store.get_by_email(email):
            return JSONResponse(status_code=409, content={"ok": False, "error": "该邮箱已注册"})
        try:
            user = auth_store.create_email_user(email, hash_password(password))
        except Exception:
            return JSONResponse(status_code=500, content={"ok": False, "error": "注册失败"})
        return _user_response(user, status=201)

    @app.post("/auth/login")
    async def auth_login(request: Request):
        try:
            body = await request.json()
        except Exception:
            body = {}
        email = str(body.get("email", "")).strip()
        password = str(body.get("password", ""))
        user = auth_store.get_by_email(email)
        if not user or not user.password_hash:
            return JSONResponse(status_code=401, content={"ok": False, "error": "邮箱或密码错误"})
        if not verify_password(password, user.password_hash):
            return JSONResponse(status_code=401, content={"ok": False, "error": "邮箱或密码错误"})
        return _user_response(user)

    @app.post("/auth/google")
    async def auth_google(request: Request):
        try:
            body = await request.json()
        except Exception:
            body = {}
        token = str(body.get("id_token") or body.get("credential") or "").strip()
        if not token:
            return JSONResponse(status_code=400, content={"ok": False, "error": "缺少 id_token"})
        try:
            claims = verify_google_id_token(token)
        except ValueError as e:
            return JSONResponse(status_code=400, content={"ok": False, "error": str(e)})
        except Exception:
            return JSONResponse(status_code=401, content={"ok": False, "error": "Google 登录验证失败"})
        user = auth_store.create_or_link_google_user(claims["email"], claims["sub"])
        return _user_response(user)

    @app.get("/auth/me")
    async def auth_me(authorization: Optional[str] = Header(None)):
        user = user_from_bearer(authorization, auth_store)
        if not user:
            return JSONResponse(status_code=401, content={"ok": False, "error": "未登录或 token 无效"})
        return JSONResponse(content={"ok": True, "user": auth_store.public_dict(user)})

    @app.get("/auth/config")
    async def auth_config():
        """前端读取 Google Client ID 等公开配置。"""
        gid = os.getenv("GOOGLE_CLIENT_ID", "").strip()
        mock = os.getenv("AUTH_DEV_MOCK_GOOGLE", "").lower() in ("1", "true", "yes")
        return JSONResponse(
            content={
                "ok": True,
                "google_client_id": gid or None,
                "google_enabled": bool(gid) or mock,
                "dev_mock_google": mock,
            }
        )

    return auth_store
