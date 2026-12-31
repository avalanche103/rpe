from __future__ import annotations

import re
import shutil
import sqlite3
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from app.config import ROOT_DIR, get_settings

BACKUP_NAME_RE = re.compile(r"^[A-Za-z0-9._-]+\.db$")
SQLITE_HEADER = b"SQLite format 3\x00"
_BACKUP_LOCK = threading.Lock()


@dataclass(frozen=True)
class BackupFile:
    name: str
    path: Path
    size: int
    created_at: datetime


def sqlite_db_path() -> Path:
    url = get_settings().database_url
    if not url.startswith("sqlite:///"):
        raise RuntimeError("Бэкап поддерживается только для SQLite")
    path = Path(url.replace("sqlite:///", "", 1))
    if not path.is_absolute():
        path = ROOT_DIR / path
    return path


def backup_dir() -> Path:
    configured = get_settings().backup_dir.strip()
    path = Path(configured) if configured else sqlite_db_path().parent / "backups"
    if not path.is_absolute():
        path = ROOT_DIR / path
    path.mkdir(parents=True, exist_ok=True)
    return path


def is_sqlite_file(path: Path) -> bool:
    if not path.is_file() or path.stat().st_size < 16:
        return False
    with path.open("rb") as handle:
        return handle.read(16) == SQLITE_HEADER


def safe_backup_path(name: str) -> Path:
    if not BACKUP_NAME_RE.fullmatch(name):
        raise ValueError("Некорректное имя бэкапа")
    path = (backup_dir() / name).resolve()
    if path.parent != backup_dir().resolve():
        raise ValueError("Некорректное имя бэкапа")
    return path


def _copy_sqlite(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    src = sqlite3.connect(f"file:{source.as_posix()}?mode=ro", uri=True)
    dst = sqlite3.connect(target.as_posix())
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()


def create_backup(prefix: str = "rpe") -> Path:
    source = sqlite_db_path()
    if not source.exists():
        raise FileNotFoundError("База не найдена")
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    target = backup_dir() / f"{prefix}-{stamp}.db"
    with _BACKUP_LOCK:
        _copy_sqlite(source, target)
        prune_backups()
    return target


def list_backups() -> list[BackupFile]:
    items = []
    for path in backup_dir().glob("*.db"):
        if not path.is_file():
            continue
        stat = path.stat()
        items.append(
            BackupFile(
                name=path.name,
                path=path,
                size=stat.st_size,
                created_at=datetime.fromtimestamp(stat.st_mtime),
            )
        )
    items.sort(key=lambda item: item.created_at, reverse=True)
    return items


def prune_backups(keep_days: int | None = None) -> int:
    days = get_settings().backup_keep_days if keep_days is None else keep_days
    cutoff = datetime.now() - timedelta(days=days)
    removed = 0
    files = list_backups()
    for item in files[1:]:
        if item.created_at < cutoff:
            item.path.unlink(missing_ok=True)
            removed += 1
    return removed


def restore_database(source: Path) -> Path:
    source = source.resolve()
    if not is_sqlite_file(source):
        raise ValueError("Файл не является базой SQLite")
    db_path = sqlite_db_path()
    with _BACKUP_LOCK:
        safety = backup_dir() / f"rpe-before-restore-{datetime.now().strftime('%Y%m%d-%H%M%S')}.db"
        if db_path.exists():
            _copy_sqlite(db_path, safety)
        from app.db import engine

        engine.dispose()
        tmp = db_path.with_name(db_path.name + ".restore-tmp")
        shutil.copy2(source, tmp)
        for suffix in ("-wal", "-shm", "-journal"):
            sidecar = Path(str(db_path) + suffix)
            sidecar.unlink(missing_ok=True)
        tmp.replace(db_path)
        prune_backups()
    return safety


def run_scheduled_backup() -> Path:
    return create_backup()
