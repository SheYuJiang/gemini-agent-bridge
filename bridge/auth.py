"""OAuth 2.1 认证提供器：固定预置 Client ID/Secret + 6 位 PIN 授权确认 + DPAPI 加密持久化。"""
from __future__ import annotations

import secrets
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
    AuthorizeError,
    OAuthAuthorizationServerProvider,
    RefreshToken,
    RegistrationError,
    TokenError,
    construct_redirect_uri,
)
from mcp.shared.auth import InvalidRedirectUriError, OAuthClientInformationFull, OAuthToken
from pydantic import AnyUrl

from .config import read_encrypted_json, write_encrypted_json

ALLOWED_REDIRECT_SUFFIXES = (
    ".google.com",
    "google.com",
    ".googleusercontent.com",
    "localhost",
    "127.0.0.1",
)


class FlexibleGoogleClient(OAuthClientInformationFull):
    """允许合法的 Google HTTPS 回调与本机测试回调，并在授权页由用户输 PIN 亲自确认。"""

    def validate_redirect_uri(self, redirect_uri: AnyUrl | None) -> AnyUrl:
        if redirect_uri is None:
            if self.redirect_uris and len(self.redirect_uris) == 1:
                return self.redirect_uris[0]
            raise InvalidRedirectUriError("必须提供 redirect_uri。")
        parsed = urlparse(str(redirect_uri))
        host = (parsed.hostname or "").lower()
        if parsed.scheme == "https" and any(host == s or host.endswith(s) for s in ALLOWED_REDIRECT_SUFFIXES):
            return redirect_uri
        if parsed.scheme in ("http", "https") and host in ("127.0.0.1", "localhost"):
            return redirect_uri
        if self.redirect_uris and redirect_uri in self.redirect_uris:
            return redirect_uri
        raise InvalidRedirectUriError(f"不允许的回调地址: {redirect_uri}")


@dataclass
class PendingApproval:
    req_id: str
    client_id: str
    params: AuthorizationParams
    created_at: float
    expires_at: float


class BridgeOAuthProvider(OAuthAuthorizationServerProvider[AuthorizationCode, RefreshToken, AccessToken]):
    def __init__(self, store_path: Path, issuer_url: str = "http://127.0.0.1:8765") -> None:
        self._store_path = store_path
        self._issuer_url = issuer_url.rstrip("/")
        self._lock = threading.RLock()

        self._client_id: str = ""
        self._client_secret: str = ""
        self._auth_method: str = "client_secret_post"
        self._pin: str = ""
        self._pin_expires_at: float = 0.0

        self._pending: dict[str, PendingApproval] = {}
        self._auth_codes: dict[str, AuthorizationCode] = {}
        self._access_tokens: dict[str, AccessToken] = {}
        self._refresh_tokens: dict[str, RefreshToken] = {}

        self._load_or_init()
        self.rotate_pin()

    def set_issuer_url(self, issuer_url: str) -> None:
        with self._lock:
            self._issuer_url = issuer_url.rstrip("/")

    def _load_or_init(self) -> None:
        data = read_encrypted_json(self._store_path)
        if data and data.get("client_id") and data.get("client_secret"):
            self._client_id = str(data["client_id"])
            self._client_secret = str(data["client_secret"])
            self._auth_method = str(data.get("auth_method", "client_secret_post"))
            now = time.time()
            for tok_str, item in (data.get("access_tokens") or {}).items():
                if item.get("expires_at", 0) > now:
                    self._access_tokens[tok_str] = AccessToken(**item)
            for tok_str, item in (data.get("refresh_tokens") or {}).items():
                if not item.get("expires_at") or item["expires_at"] > now:
                    self._refresh_tokens[tok_str] = RefreshToken(**item)
        else:
            self._client_id = "gemini-bridge-" + secrets.token_urlsafe(12)
            self._client_secret = secrets.token_urlsafe(32)
            self._save()

    def _save(self) -> None:
        with self._lock:
            payload = {
                "client_id": self._client_id,
                "client_secret": self._client_secret,
                "auth_method": self._auth_method,
                "access_tokens": {k: v.model_dump(mode="json") for k, v in self._access_tokens.items()},
                "refresh_tokens": {k: v.model_dump(mode="json") for k, v in self._refresh_tokens.items()},
            }
            write_encrypted_json(self._store_path, payload)

    def get_credentials_info(self) -> dict[str, Any]:
        with self._lock:
            if time.time() >= self._pin_expires_at:
                self.rotate_pin()
            return {
                "client_id": self._client_id,
                "client_secret": self._client_secret,
                "auth_method": self._auth_method,
                "pin": self._pin,
                "pin_remaining_seconds": max(0, int(self._pin_expires_at - time.time())),
                "active_tokens": len(self._access_tokens),
                "pending_requests": len(self._pending),
            }

    def set_auth_method(self, method: str) -> None:
        if method not in ("client_secret_post", "client_secret_basic"):
            raise ValueError("auth_method 只能是 client_secret_post 或 client_secret_basic")
        with self._lock:
            self._auth_method = method
            self._save()

    def rotate_pin(self, ttl_seconds: int = 600) -> str:
        with self._lock:
            self._pin = f"{secrets.randbelow(1000000):06d}"
            self._pin_expires_at = time.time() + ttl_seconds
            return self._pin

    def reset_credentials(self) -> dict[str, Any]:
        with self._lock:
            self._client_id = "gemini-bridge-" + secrets.token_urlsafe(12)
            self._client_secret = secrets.token_urlsafe(32)
            self._access_tokens.clear()
            self._refresh_tokens.clear()
            self._auth_codes.clear()
            self._pending.clear()
            self.rotate_pin()
            self._save()
            return self.get_credentials_info()

    def revoke_all_tokens(self) -> int:
        with self._lock:
            count = len(self._access_tokens) + len(self._refresh_tokens)
            self._access_tokens.clear()
            self._refresh_tokens.clear()
            self._auth_codes.clear()
            self._pending.clear()
            self._save()
            return count

    # --- OAuthAuthorizationServerProvider 实现 ---

    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        with self._lock:
            if not secrets.compare_digest(client_id, self._client_id):
                return None
            return FlexibleGoogleClient(
                client_id=self._client_id,
                client_secret=self._client_secret,
                client_name="Gemini Agent Bridge Local Client",
                redirect_uris=[AnyUrl("https://gemini.google.com/callback")],
                grant_types=["authorization_code", "refresh_token"],
                response_types=["code"],
                token_endpoint_auth_method=self._auth_method,  # type: ignore[arg-type]
                scope="mcp:tools",
            )

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        raise RegistrationError(
            error="invalid_client_metadata",
            error_description="本服务已关闭公开动态注册，请在本机控制面板复制预置的 OAuth 客户端 ID 和密钥。",
        )

    async def authorize(self, client: OAuthClientInformationFull, params: AuthorizationParams) -> str:
        with self._lock:
            now = time.time()
            # 清理过期的待审批请求
            self._pending = {k: v for k, v in self._pending.items() if v.expires_at > now}
            req_id = secrets.token_urlsafe(24)
            self._pending[req_id] = PendingApproval(
                req_id=req_id,
                client_id=client.client_id,
                params=params,
                created_at=now,
                expires_at=now + 300,
            )
            return f"{self._issuer_url}/approve?req={req_id}"

    def get_pending(self, req_id: str) -> PendingApproval | None:
        with self._lock:
            item = self._pending.get(req_id)
            if item and item.expires_at > time.time():
                return item
            self._pending.pop(req_id, None)
            return None

    def approve_with_pin(self, req_id: str, pin: str) -> str:
        """校验 6 位 PIN 码，签发授权码并返回最终跳转 URL。"""
        with self._lock:
            pending = self.get_pending(req_id)
            if not pending:
                raise AuthorizeError(error="invalid_request", error_description="授权请求已过期或不存在，请在 Gemini 中重新发起连接。")
            if time.time() >= self._pin_expires_at:
                self.rotate_pin()
                raise AuthorizeError(error="access_denied", error_description="PIN 码已过期，已自动刷新，请查看本机控制面板的新 PIN 码。")
            if not secrets.compare_digest(pin.strip(), self._pin):
                raise AuthorizeError(error="access_denied", error_description="6 位 PIN 码不正确，请核对本机控制面板。")

            # 验证通过，一次性消耗该请求并轮换 PIN
            self._pending.pop(req_id, None)
            self.rotate_pin()

            code_str = secrets.token_urlsafe(32)
            auth_code = AuthorizationCode(
                code=code_str,
                scopes=pending.params.scopes or ["mcp:tools"],
                expires_at=time.time() + 180,
                client_id=pending.client_id,
                code_challenge=pending.params.code_challenge,
                redirect_uri=pending.params.redirect_uri,
                redirect_uri_provided_explicitly=pending.params.redirect_uri_provided_explicitly,
                resource=pending.params.resource,
                subject="local-owner",
            )
            self._auth_codes[code_str] = auth_code
            return construct_redirect_uri(
                str(pending.params.redirect_uri),
                code=code_str,
                state=pending.params.state,
            )

    def reject_pending(self, req_id: str) -> str | None:
        with self._lock:
            pending = self._pending.pop(req_id, None)
            if not pending:
                return None
            return construct_redirect_uri(
                str(pending.params.redirect_uri),
                error="access_denied",
                state=pending.params.state,
            )

    async def load_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: str
    ) -> AuthorizationCode | None:
        with self._lock:
            code = self._auth_codes.get(authorization_code)
            if not code or code.client_id != client.client_id or code.expires_at <= time.time():
                return None
            return code

    async def exchange_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: AuthorizationCode
    ) -> OAuthToken:
        with self._lock:
            if authorization_code.code not in self._auth_codes:
                raise TokenError(error="invalid_grant", error_description="授权码无效或已使用。")
            self._auth_codes.pop(authorization_code.code, None)
            return self._issue_tokens(
                client_id=client.client_id,
                scopes=authorization_code.scopes,
                resource=authorization_code.resource,
            )

    async def load_refresh_token(self, client: OAuthClientInformationFull, refresh_token: str) -> RefreshToken | None:
        with self._lock:
            rt = self._refresh_tokens.get(refresh_token)
            if not rt or rt.client_id != client.client_id:
                return None
            if rt.expires_at and rt.expires_at <= time.time():
                self._refresh_tokens.pop(refresh_token, None)
                self._save()
                return None
            return rt

    async def exchange_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: RefreshToken, scopes: list[str]
    ) -> OAuthToken:
        with self._lock:
            if refresh_token.token not in self._refresh_tokens:
                raise TokenError(error="invalid_grant", error_description="刷新令牌无效。")
            self._refresh_tokens.pop(refresh_token.token, None)
            return self._issue_tokens(
                client_id=client.client_id,
                scopes=scopes or refresh_token.scopes,
                resource=refresh_token.resource,
            )

    async def load_access_token(self, token: str) -> AccessToken | None:
        with self._lock:
            at = self._access_tokens.get(token)
            if not at:
                return None
            if at.expires_at and at.expires_at <= time.time():
                self._access_tokens.pop(token, None)
                self._save()
                return None
            return at

    async def revoke_token(self, token: AccessToken | RefreshToken) -> None:
        with self._lock:
            self._access_tokens.pop(token.token, None)
            self._refresh_tokens.pop(token.token, None)
            self._save()

    def _issue_tokens(self, client_id: str, scopes: list[str], resource: str | None) -> OAuthToken:
        now = int(time.time())
        access_ttl = 3600 * 12  # 12 小时
        refresh_ttl = 3600 * 24 * 30  # 30 天

        at_str = "gab_at_" + secrets.token_urlsafe(36)
        rt_str = "gab_rt_" + secrets.token_urlsafe(36)

        self._access_tokens[at_str] = AccessToken(
            token=at_str,
            client_id=client_id,
            scopes=scopes or ["mcp:tools"],
            expires_at=now + access_ttl,
            resource=resource,
            subject="local-owner",
        )
        self._refresh_tokens[rt_str] = RefreshToken(
            token=rt_str,
            client_id=client_id,
            scopes=scopes or ["mcp:tools"],
            expires_at=now + refresh_ttl,
            resource=resource,
            subject="local-owner",
        )
        self._save()
        return OAuthToken(
            access_token=at_str,
            token_type="Bearer",
            expires_in=access_ttl,
            scope=" ".join(scopes or ["mcp:tools"]),
            refresh_token=rt_str,
        )
