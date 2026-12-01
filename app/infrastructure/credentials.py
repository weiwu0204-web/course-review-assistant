"""按账号隔离的模型 API Key 对称加密托管（AES-256-GCM + AAD 绑定 owner）与运行时配置解析。"""

from __future__ import annotations

import base64
import binascii
from dataclasses import dataclass
import hashlib
import os
from typing import Literal

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sqlalchemy import delete, insert, select

from app.config import AI_PROVIDERS, Settings, effective_provider
from app.infrastructure.database import Database
from migrations.v0003 import account_credentials

CIPHER_PREFIX = "v1:"
NONCE_BYTES = 12


class CredentialInputError(Exception):
    """客户端提交的服务商或 API Key 格式不合法（映射 422）。"""


class CredentialNotConfiguredError(Exception):
    """当前模式要求用户先绑定个人 API Key（映射 422 / Worker missing_api_key）。"""


class CredentialUnavailableError(Exception):
    """服务端未配置加密主密钥，或密文完整性/归属认证失败（映射 503）。"""


def mask_api_key(api_key: str) -> str:
    clean = api_key.strip()
    return f"****{clean[-4:]}" if len(clean) >= 8 else "****"


class CredentialBox:
    """使用 AES-256-GCM 加密用户凭据，并将 owner_id 作为 AAD 阻止跨账号密文移植。"""

    def __init__(self, secret: str):
        clean = secret.strip()
        if len(clean) < 16:
            raise ValueError("PPT_SERVICE_CREDENTIAL_SECRET must be at least 16 characters")
        key = hashlib.blake2b(clean.encode("utf-8"), person=b"ppt-byok-v1", digest_size=32).digest()
        self._aes = AESGCM(key)

    def encrypt(self, owner_id: str, api_key: str) -> str:
        nonce = os.urandom(NONCE_BYTES)
        ct = self._aes.encrypt(nonce, api_key.encode("utf-8"), owner_id.encode("utf-8"))
        encoded = base64.urlsafe_b64encode(nonce + ct).decode("ascii")
        return f"{CIPHER_PREFIX}{encoded}"

    def decrypt(self, owner_id: str, token: str) -> str:
        if not token.startswith(CIPHER_PREFIX):
            raise CredentialUnavailableError("未知凭据密文版本")
        try:
            raw = base64.urlsafe_b64decode(token[len(CIPHER_PREFIX):].encode("ascii"))
            if len(raw) <= NONCE_BYTES + 16:
                raise ValueError("ciphertext truncated")
            nonce, payload = raw[:NONCE_BYTES], raw[NONCE_BYTES:]
            plain = self._aes.decrypt(nonce, payload, owner_id.encode("utf-8"))
            return plain.decode("utf-8")
        except (InvalidTag, ValueError, UnicodeDecodeError, binascii.Error) as exc:
            raise CredentialUnavailableError("个人模型密钥完整性校验失败，请重新配置") from exc


@dataclass(frozen=True)
class ResolvedRuntime:
    mode: Literal["user", "server", "demo"]
    settings: Settings | None
    prices: dict[str, float] | None


class CredentialStore:
    """账号模型密钥存储与运行时模型参数解析。"""

    def __init__(self, db: Database, box: CredentialBox | None = None):
        self.db = db
        self.box = box

    @staticmethod
    def providers() -> list[dict]:
        items: list[dict] = []
        for pid, cfg in AI_PROVIDERS.items():
            tiers = [
                {"id": tid, "label": tcfg.get("tier_label", tid)}
                for tid, tcfg in (cfg.get("tiers") or {}).items()
            ]
            items.append({
                "id": pid,
                "name": cfg["name"],
                "price_note": cfg.get("price_note", ""),
                "default_tier": cfg.get("default_tier", ""),
                "tiers": tiers,
            })
        return items

    def _row(self, owner_id: str):
        with self.db.engine.connect() as conn:
            return conn.execute(
                select(account_credentials).where(account_credentials.c.owner_id == owner_id)
            ).mappings().first()

    def has_key(self, owner_id: str) -> bool:
        with self.db.engine.connect() as conn:
            return conn.scalar(
                select(account_credentials.c.owner_id).where(account_credentials.c.owner_id == owner_id)
            ) is not None

    def status(self, owner_id: str, *, fallback_mode: str = "demo") -> dict:
        row = self._row(owner_id)
        if not row:
            eff_mode = "byok_unconfigured" if fallback_mode == "byok" else fallback_mode
            return {
                "configured": False,
                "provider_id": "",
                "provider_name": "",
                "tier": "",
                "key_tail": "",
                "effective_mode": eff_mode,
            }
        eff, tier_id = effective_provider(row["provider_id"], row["tier"])
        return {
            "configured": True,
            "provider_id": row["provider_id"],
            "provider_name": (eff or {}).get("name", row["provider_id"]),
            "tier": tier_id,
            "key_tail": row["key_tail"],
            "effective_mode": "user",
        }

    def save(self, owner_id: str, provider_id: str, api_key: str, tier: str = "") -> dict:
        pid = provider_id.strip()
        eff, tier_id = effective_provider(pid, tier.strip())
        if eff is None:
            raise CredentialInputError("不支持的模型服务商")
        clean_key = api_key.strip()
        if not (8 <= len(clean_key) <= 256) or not all(33 <= ord(ch) <= 126 for ch in clean_key):
            raise CredentialInputError("API Key 格式无效（需为 8–256 位非空白可见字符）")
        if self.box is None:
            raise CredentialUnavailableError("当前服务未配置凭据加密主密钥，暂无法保存个人 Key")
        ciphertext = self.box.encrypt(owner_id, clean_key)
        tail = mask_api_key(clean_key)
        with self.db.engine.begin() as conn:
            conn.execute(delete(account_credentials).where(account_credentials.c.owner_id == owner_id))
            conn.execute(insert(account_credentials).values(
                owner_id=owner_id,
                provider_id=pid,
                tier=tier_id,
                key_tail=tail,
                ciphertext=ciphertext,
                updated_at=self.db.now(conn),
            ))
        return self.status(owner_id)

    def clear(self, owner_id: str) -> None:
        with self.db.engine.begin() as conn:
            conn.execute(delete(account_credentials).where(account_credentials.c.owner_id == owner_id))

    def resolve_runtime(
        self,
        owner_id: str,
        *,
        generator_mode: str = "demo",
        server_settings: Settings | None = None,
        server_prices: dict[str, float] | None = None,
        max_tokens: int = 16384,
        timeout: int = 300,
    ) -> ResolvedRuntime:
        row = self._row(owner_id) if owner_id else None
        if row is not None:
            if self.box is None:
                raise CredentialUnavailableError("当前服务未配置凭据加密主密钥")
            plain_key = self.box.decrypt(owner_id, row["ciphertext"])
            eff, _ = effective_provider(row["provider_id"], row["tier"])
            if eff is None:
                raise CredentialUnavailableError("已绑定的模型服务商配置不可用")
            settings = Settings(
                _env_file=None,
                ai_api_key=plain_key,
                ai_base_url=eff["base_url"],
                ai_model=eff["model"],
                ai_vision_model=eff.get("vision_model", ""),
                ai_thinking_off=dict(eff.get("thinking_off") or {}),
                ai_max_tokens=max_tokens,
                ai_timeout_seconds=timeout,
                ai_max_retries=1,
            )
            prices = {"price_in": float(eff["price_in"]), "price_out": float(eff["price_out"])}
            return ResolvedRuntime("user", settings, prices)

        if generator_mode == "byok":
            raise CredentialNotConfiguredError("请先在模型设置中填入个人 API Key")
        if generator_mode == "model" and server_settings is not None:
            return ResolvedRuntime("server", server_settings, server_prices)
        return ResolvedRuntime("demo", None, None)
