from __future__ import annotations

import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from cryptography.fernet import InvalidToken

from .profile import _fernet


def backup_database(database: str | Path, destination: str | Path) -> Path:
    """Create a consistent SQLite backup and encrypt it with the profile key."""
    source = Path(database)
    target = Path(destination)
    target.parent.mkdir(parents=True, exist_ok=True)
    plaintext = target.with_suffix(target.suffix + ".plain.tmp")
    try:
        plaintext.touch(mode=0o600, exist_ok=False)
        src = sqlite3.connect(source)
        dst = sqlite3.connect(plaintext)
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()
        target.write_bytes(_fernet().encrypt(plaintext.read_bytes()))
        os.chmod(target, 0o600)
    finally:
        plaintext.unlink(missing_ok=True)
    return target


def restore_database(archive: str | Path, destination: str | Path) -> Path:
    """Restore an encrypted backup to a new/empty database path after integrity check."""
    target = Path(destination)
    if target.exists() and target.stat().st_size:
        raise FileExistsError("restore destination must be absent or empty")
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(target.suffix + ".restore.tmp")
    try:
        data = _fernet().decrypt(Path(archive).read_bytes())
    except InvalidToken as exc:
        raise ValueError("backup decryption failed; check encryption key") from exc
    try:
        temporary.write_bytes(data)
        db = sqlite3.connect(temporary)
        try:
            if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise ValueError("backup database integrity check failed")
        finally:
            db.close()
        os.replace(temporary, target)
        os.chmod(target, 0o600)
    finally:
        temporary.unlink(missing_ok=True)
    return target
