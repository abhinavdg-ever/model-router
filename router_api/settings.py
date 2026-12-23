"""API settings, all from the environment. Model and Azure settings stay in router_config.json."""
from __future__ import annotations

import os
from dataclasses import dataclass, field

from router_api.passwords import parse_passwords

# The test UI's shared password (frontend-test). Only its salted hash is here; turn it off with <prefix>UI_LOGIN=false
UI_PASSWORD_HASH = "sha256.QogZQoaEf8TYEpxJ-Jz97w.s-snJnGRGNE-4ByXHTOazE3THhW-I9r6QIxG1GVQETc"


def _flag(name: str, default: bool) -> bool:
    value = os.environ.get(name)
    return default if value is None else value.strip().lower() in ("1", "true", "yes", "on")


@dataclass(frozen=True, eq=False)
class ApiSettings:
    api_keys: tuple[str, ...] = ()
    passwords: dict[str, str] = field(default_factory=dict)   # label to password hash; see passwords.py
    allow_no_auth: bool = False          # local development only: every request is accepted
    ui_login: bool = False               # accept the test UI's password (from_env turns it on)
    docs_enabled: bool = True
    max_file_mb: float = 10.0
    max_files: int = 20
    host: str = "127.0.0.1"
    port: int = 8080
    cors_origins: tuple[str, ...] = field(default_factory=tuple)
    usage_log: str | None = None         # JSON-lines file of every model call; see usage.py

    prefix: str = "MODEL_ROUTER_API_"

    @classmethod
    def from_env(cls, prefix: str = "MODEL_ROUTER_API_", port: int = 8080) -> "ApiSettings":
        """Each service reads its own variables: MODEL_ROUTER_API_KEYS, INCLUSION_API_KEYS, ..."""
        def env(name: str, default: str = "") -> str:
            return os.environ.get(prefix + name, default)

        def listed(name: str) -> tuple[str, ...]:
            return tuple(v.strip() for v in env(name).split(",") if v.strip())

        try:
            passwords = parse_passwords(env("PASSWORDS"))
        except ValueError as e:
            raise RuntimeError(f"{prefix}PASSWORDS {e}") from None
        return cls(api_keys=listed("KEYS"),
                   passwords=passwords,
                   allow_no_auth=_flag(prefix + "NO_AUTH", False),
                   ui_login=_flag(prefix + "UI_LOGIN", True),
                   docs_enabled=_flag(prefix + "DOCS", True),
                   max_file_mb=float(env("MAX_FILE_MB", "10")),
                   max_files=int(env("MAX_FILES", "20")),
                   host=env("HOST", "127.0.0.1"),
                   port=int(env("PORT", str(port))),
                   cors_origins=listed("CORS"),
                   usage_log=env("USAGE_LOG") or None,
                   prefix=prefix)

    def check(self) -> None:
        """Refuse to start without keys: PHI goes through this service."""
        if not self.api_keys and not self.passwords and not self.allow_no_auth:
            raise RuntimeError(f"Set {self.prefix}KEYS or {self.prefix}PASSWORDS (python -m router_api.passwords new <label>). "
                               f"For local development only, {self.prefix}NO_AUTH=true turns authentication off.")
        if any(len(k) < 24 for k in self.api_keys):
            raise RuntimeError(f"Every API key in {self.prefix}KEYS needs at least 24 characters "
                               "(python -c \"import secrets; print(secrets.token_urlsafe(32))\")")
