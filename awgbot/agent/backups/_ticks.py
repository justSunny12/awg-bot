"""_ticks.py — месячная копия и копия по событию операциями договора.

Шаги — те же и в том же порядке, что у планировщика прежнего слоя (он ведёт
копии сам и этих операций не зовёт): отметка или месяц, кто держит копию,
снятие (шагом, который прежний слой даёт подменить), почта, закрытие по
доставке. Почта уходит отсюда прежними словами (портом); в чат файл доставляет
тот, кто показывает: факт `made` — копия снята и ждёт доставки, её отметка и
месяц не закрыты.
"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any

from awgbot.agent.backups import _contract, _events, _slots
from awgbot.agent.backups._crypto import BackupKeyMissing
from awgbot.agent.backups.model import CopyFact, Made
from awgbot.proto.types import Moment

if TYPE_CHECKING:
    from awgbot.agent.backups.ops import Backups


def _made(m: Backups, paths: list[str], made_at: Moment, due: dict[str, Any] | None) -> Made:
    cap = _slots.caption(m, due)
    return _contract.made(paths, made_at, _contract.caption(m.clock, cap, due), cap.partial)


def _mailed(m: Backups, paths: list[str], due: dict[str, Any] | None) -> bool | None:
    """Почта выбрана и ушла — `True`; выбрана, не ушла — `False`; не выбрана — `None`."""
    if _events.channel(m) != "email":
        return None
    try:
        m.p.hooks.mail_copy(paths, due)
    except Exception:                                # noqa: BLE001 — не ушло почтой: файл ждёт доставки в чат
        return False
    return True


def _file_moment(m: Backups, path: str) -> Moment:
    """Когда снята копия по событию: файл, собранный прошлым тактом и не
    доставленный, — тот же, его момент — момент файла."""
    try:
        return m.clock.moment(datetime.fromtimestamp(m.p.files.mtime(Path(path)), tz=timezone.utc))
    except (OSError, ValueError, OverflowError):
        return m.clock.moment()


def event_tick(m: Backups) -> list[CopyFact]:
    due = _events.event_take(m)
    if not due:
        return []
    try:
        paths = _events.event_paths(m, due)
    except BackupKeyMissing:
        return []
    copy = _made(m, paths, _file_moment(m, paths[0]), due)
    sent = _mailed(m, paths, due)
    if sent:
        _events.event_done(m, str(due.get("at") or ""))
        return [CopyFact(kind="mailed", copy=copy)]
    return [CopyFact(kind="made", copy=copy, mail_failed=sent is False)]


def monthly(m: Backups, catchup: bool) -> list[CopyFact]:
    if not m.p.setup.backup_enabled():
        return []
    month = _events.month(m)
    ym, last = month.ym, month.last
    if last and last >= ym:                          # сделано; новее «сейчас» — пояс сменился на западный
        return []
    if catchup and not m.p.setup.planned_passed():
        return []                                    # назначенный момент ещё впереди — крон своё сделает
    if last is None:
        _events.month_done(m, ym)                    # первый запуск — только фиксация
        return []
    held = m.p.hooks.rekey_busy()
    if held is not None:
        return [CopyFact(kind="busy", busy=_contract.busy(held))]
    made_at = m.clock.moment()
    try:
        paths = m.p.hooks.make()
    except BackupKeyMissing:
        if _events.nokey_noticed(m) >= ym:
            return []
        _events.nokey_noted(m, ym)
        return [CopyFact(kind="missed", has_slots=bool(m.p.slots.gateways()))]
    copy = _made(m, paths, made_at, None)
    sent = _mailed(m, paths, None)
    if sent:
        _events.month_done(m, ym)
        _events.event_covered(m, made_at)
        return [CopyFact(kind="mailed", copy=copy)]
    return [CopyFact(kind="made", copy=copy, mail_failed=sent is False)]
