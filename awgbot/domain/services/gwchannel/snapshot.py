"""snapshot.py — снимок состояния шлюза: приём дельт, возраст, забыть слот.

Тело — у модуля канала агента (`agent/slots/snapshot/_snapshot.py`); здесь
прежние имена методов и разбор времени отправки по поясу показа (порт `Host`
модуля зовёт его отсюда).
"""
from __future__ import annotations

from awgbot.util import timeutil

from .common import chan


class SnapshotMixin:
    # ── снимок ───────────────────────────────────────────────────────────────

    def gwlink_snapshot_in(self, slot_id: int, patch: dict, rev: int, full: bool) -> bool:
        """Принять `snap` или `delta`. False — разрыв нумерации: вызывающий
        попросит полный снимок и начнёт счёт заново."""
        return chan(self).snapshot_in(slot_id, patch, rev, full)

    @staticmethod
    def _gwlink_sent_at(ts) -> str:
        """Время отправки по часам шлюза, ISO. В сообщение канала оно приходит
        unix-числом из конверта — и это правильный источник для сверки часов:
        время отправки, а не время тика, когда снимок был снят (тот мог быть
        три минуты назад, и сверка врала бы про часы при идеальных часах)."""
        raw = str(ts or "").strip()
        if raw.isdigit():
            from datetime import datetime, timezone
            try:
                dt = datetime.fromtimestamp(int(raw), tz=timezone.utc).astimezone(timeutil.TZ)
            except (OverflowError, OSError, ValueError):
                return ""
            return timeutil.to_iso(dt)
        return raw[:40]

    def gwlink_snapshot(self, slot_id: int) -> dict:
        return chan(self).snapshot(slot_id)

    def gwlink_snapshot_age(self, slot_id: int) -> int | None:
        """Секунд с приёма ПО ЧАСАМ СЕРВЕРА; None — снимка не было."""
        return chan(self).snapshot_age(slot_id)

    def gwlink_forget(self, slot_id: int) -> None:
        """Замена устройства и снятие слота: ключи канала и документа уходят
        вместе с прежним устройством — по реестру slotkeys, пометка «устройство»."""
        chan(self).forget(slot_id)
