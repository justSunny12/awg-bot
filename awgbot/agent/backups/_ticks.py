"""_ticks.py — месячная копия и копия по событию операциями договора.

Шаги — те же и в том же порядке, что прежде вёл сам планировщик (теперь он зовёт
эти операции и доставляет файл в чат): отметка или месяц, кто держит копию,
снятие, почта, закрытие по доставке. Шаги, которые прежний слой даёт подменить на
своём экземпляре (снятие, канал копий, отметка события, её файл и закрытие), —
через `Hooks`.

Почта уходит отсюда прежними словами (портом) и, ушла, — закрывает всё сразу. В
чат файл доставляет тот, кто показывает: факт `made` — копия снята и ждёт
доставки; её отметку или месяц закрывает `copy_delivered` после доставки (или
после отказа чата насовсем), не доставлено — не закрывает ничто. Месяц месячной
копии до доставки — память процесса: перезапуск между снятием и доставкой месяц
не закрывает, и догон на старте снимет копию заново. Доставка закрывает месяц
своей копии, а не последней снятой: два задания (догон на старте и расписание)
могут снять по копии, и доставленная первая закрывает месяц, даже когда вторая
не дошла — повтор той уже ничего не снимет. «Фразы нет» говорит тоже
показывающий: `missed` несёт, сказано ли уже о пропуске месяца, а отметку
«сказано» ставит `missed_told` — после того, как сказано.

Копии ведёт основа на своём хосте: гостевой экземпляр отказывает до тел.
"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any

from awgbot.agent.backups import _contract, _events, _slots
from awgbot.agent.backups._crypto import BackupKeyMissing
from awgbot.agent.backups._flows import host_only
from awgbot.agent.backups.model import CopyFact, Made
from awgbot.proto.types import Moment

if TYPE_CHECKING:
    from awgbot.agent.backups.ops import Backups


def _made(m: Backups, paths: list[str], made_at: Moment, due: dict[str, Any] | None) -> Made:
    cap = _slots.caption(m, due)
    return _contract.made(paths, made_at, _contract.caption(m.clock, cap, due), cap.partial)


def _mailed(m: Backups, paths: list[str], due: dict[str, Any] | None) -> bool | None:
    """Почта выбрана и ушла — `True`; выбрана, не ушла — `False`; не выбрана — `None`."""
    if m.p.hooks.channel() != "email":
        return None
    try:
        m.p.hooks.mail_copy(paths, due)
    except Exception:                                # noqa: BLE001 — не ушло почтой: файл ждёт доставки в чат
        return False
    return True


def _file_moment(m: Backups, paths: list[str]) -> Moment:
    """Когда снята копия по событию: файл, собранный прошлым тактом и не
    доставленный, — тот же, его момент — момент файла."""
    if not paths:
        return m.clock.moment()
    try:
        return m.clock.moment(datetime.fromtimestamp(m.p.files.mtime(Path(paths[0])), tz=timezone.utc))
    except (OSError, ValueError, OverflowError):
        return m.clock.moment()


def event_tick(m: Backups) -> list[CopyFact]:
    host_only(m)
    due = m.p.hooks.event_take()
    if not due:
        return []
    try:
        paths = m.p.hooks.event_paths(due)
    except BackupKeyMissing:
        return []
    at = str(due.get("at") or "")
    copy = _made(m, paths, _file_moment(m, paths), due)
    sent = _mailed(m, paths, due)
    if sent:
        m.p.hooks.event_done(at)
        return [CopyFact(kind="mailed", copy=copy, event_at=at or None)]
    return [CopyFact(kind="made", copy=copy, mail_failed=sent is False, event_at=at or None)]


def monthly(m: Backups, catchup: bool) -> list[CopyFact]:
    host_only(m)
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
        return [CopyFact(kind="missed", month=ym, told=_events.nokey_noticed(m) >= ym,
                         has_slots=bool(m.p.slots.gateways()))]
    copy = _made(m, paths, made_at, None)
    sent = _mailed(m, paths, None)
    if sent:
        m.live.month_closed(ym)
        _events.month_done(m, ym)
        m.p.hooks.event_covered(made_at)
        return [CopyFact(kind="mailed", copy=copy, month=ym)]
    m.live.months[made_at] = ym
    return [CopyFact(kind="made", copy=copy, mail_failed=sent is False, month=ym)]


def copy_delivered(m: Backups, made_at: str, event_at: str | None, refused: bool) -> None:
    """Те же закрытия в том же порядке, что у планировщика после доставки: копия
    по событию — её отметка; месячная — месяц, затем (доставлена, а не отвергнута)
    отметка события, если копия снята не раньше него. Месячная копия узнаётся по
    моменту снятия среди отданных этим процессом и закрывает свой месяц."""
    host_only(m)
    if event_at is not None:
        m.p.hooks.event_done(event_at)
        return
    month = m.live.months.get(made_at)
    if month is not None:
        m.live.month_closed(month)
        _events.month_done(m, month)
    if not refused:
        m.p.hooks.event_covered(made_at)


def missed_told(m: Backups, month: str) -> None:
    host_only(m)
    _events.nokey_noted(m, month)
