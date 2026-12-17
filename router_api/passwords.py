"""Access passwords: like an API key, but made for handing to people. Each has a label (who it was given to)
so it shows in the logs and can be revoked on its own. Only a salted hash is stored, in
MODEL_ROUTER_API_PASSWORDS (or INCLUSION_API_PASSWORDS):

    MODEL_ROUTER_API_PASSWORDS=alice=sha256.<salt>.<hash>,coding-team=sha256.<salt>.<hash>

Make one with:  python -m router_api.passwords new alice
Revoke by deleting its entry and restarting the service.

Generated passwords carry 96 random bits, so a fast salted SHA-256 is enough: guessing is out of reach
and checking every entry on each request costs microseconds.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import re
import secrets

SCHEME = "sha256"
LABEL = re.compile(r"^[A-Za-z0-9._@-]{1,64}$")
MIN_LENGTH = 16


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    return f"{SCHEME}.{_b64(salt)}.{_b64(hashlib.sha256(salt + password.encode()).digest())}"


def matches(password: str, stored: str) -> bool:
    _, salt, digest = stored.split(".")
    return hmac.compare_digest(hashlib.sha256(_unb64(salt) + password.encode()).digest(), _unb64(digest))


def find(password: str | None, passwords: dict[str, str]) -> str | None:
    """The label whose password this is, or None. Every entry is checked, so timing reveals nothing."""
    if not password:
        return None
    found = None
    for label, stored in passwords.items():
        if matches(password, stored) and found is None:
            found = label
    return found


def parse_passwords(raw: str) -> dict[str, str]:
    """label=hash pairs, comma-separated. Raises ValueError naming the bad entry, never its hash."""
    out: dict[str, str] = {}
    for n, entry in enumerate((e.strip() for e in raw.split(",")), 1):
        if not entry:
            continue
        label, sep, stored = entry.partition("=")
        label, stored = label.strip(), stored.strip()
        if not sep or not LABEL.match(label):
            raise ValueError(f"entry {n}: expected label=hash")
        parts = stored.split(".")
        if len(parts) != 3 or parts[0] != SCHEME:
            raise ValueError(f"entry {n} ({label}): not a password hash; make one with python -m router_api.passwords new")
        try:
            _unb64(parts[1]), _unb64(parts[2])
        except ValueError:
            raise ValueError(f"entry {n} ({label}): damaged hash") from None
        out[label] = stored
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m router_api.passwords",
                                     description="Make an access password: one to share, one line for .env")
    sub = parser.add_subparsers(dest="command", required=True)
    new = sub.add_parser("new", help="a generated password for one person or team")
    new.add_argument("label", help="who it is for, e.g. alice or coding-team; shows in the logs")
    new.add_argument("--password", help=f"use this instead of a generated one ({MIN_LENGTH}+ characters)")
    new.add_argument("--service", choices=["model-router", "inclusion-api"], default="model-router")
    args = parser.parse_args(argv)

    if not LABEL.match(args.label):
        parser.error("label: letters, digits and . _ @ - only, up to 64 characters")
    password = args.password or secrets.token_urlsafe(12)
    if len(password) < MIN_LENGTH:
        parser.error(f"password: at least {MIN_LENGTH} characters")
    var = "INCLUSION_API_PASSWORDS" if args.service == "inclusion-api" else "MODEL_ROUTER_API_PASSWORDS"
    print(f"Access password for {args.label} (shown once, not stored anywhere):")
    print(f"  {password}")
    print()
    print(f"Add this entry to {var} in .env (comma-separate several), then restart the service:")
    print(f"  {args.label}={hash_password(password)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
