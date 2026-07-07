"""Small helpers for hot-swappable settings stored in ``settings_kv``."""

from __future__ import annotations

from typing import TypeVar

from sqlalchemy.orm import Session

from app.db.models import SettingKV

T = TypeVar("T")


def get_runtime_setting(db: Session, key: str, default: T) -> T:
    row = db.query(SettingKV).filter(SettingKV.key == key).first()
    if row and row.value is not None:
        if isinstance(row.value, dict):
            return row.value.get("v", default)
        return row.value
    return default


def set_runtime_setting(db: Session, key: str, value) -> None:
    row = db.query(SettingKV).filter(SettingKV.key == key).first()
    payload = {"v": value}
    if row:
        row.value = payload
    else:
        db.add(SettingKV(key=key, value=payload))
