"""_remove.py — слот уходит: снятие администратором (`remove`) и уход записи устройства слота (`leaving`).

Снятие по шагам: трафик со слота уводит маршрутизация (порт `Traffic.release`; отказ — `failed{switch}`, слот на
месте); новые и отложенные ключи смены — прочь; линк: линк обвязки остаётся на новых ключах, прочие снимаются (отказ
службы хоста — `unavailable`, слот на месте). Затем одной транзакцией: запись журнала снятых (`gw_removed`), строка
слота, все ключи слота (заявка тоже), ждущие события о нём, история номера у маршрутизации (порт `Traffic.forget`),
признак «устройство — шлюз» (`devices.gateway_put`).
После коммита: токен бота (не убран — `Removed.token_left`), память слота, сессии канала и сопряжения, записи
резолвера администратора, таблица адресов в туннеле, файервол (если линк снят) — отказ этих шагов не возвращает
слот: строка журнала, сверку доведут такты. Маршрутизация, файервол, копии, обновления узнают о снятом
слоте своими тактами по коммиту слотов.

Уход записи устройства (`devices.Lifecycle.device_leaving`, в транзакции записи устройства, без шагов службы хоста).
Запись — половина пары переезда, а вторая остаётся (финал `twin_keep` снимает исходную, отмена `twin_drop` —
двойника): шлюз тот же, слот переходит на остающуюся запись. Пары нет или уходят обе записи (вторая уже прошла уход
в этой же транзакции): строка и ключи слота снимаются, как при `remove` (журнал снятых с пометкой хвоста, история
номера у маршрутизации), трафик со слота уводит такт маршрутизации по коммиту, линк и токен бота убирает такт
`slots.links` после коммита (`_tails`). Запись — не устройство слота: ничего.

Журнал снятых — для одного различения при восстановлении копии: «слотов нет, потому что сервер новый» против
«потому что все сняли»; записи — полгода, не больше 32, запись с пометкой хвоста живёт до уборки хвоста.
"""
from __future__ import annotations

import logging
from datetime import timedelta

from awgbot.agent.access.model import DeviceId
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.slots import _slot, _tails
from awgbot.agent.slots._ctx import Ctx
from awgbot.agent.slots.model import SWITCH, Removed, SlotId
from awgbot.agent.slots.store import SlotRow
from awgbot.agent.slots.store.state import REMOVED_KEEP_DAYS
from awgbot.agent.wire.gwchan.kinds import Json
from awgbot.proto import events_load
from awgbot.proto.errors import ApiError
from awgbot.proto.types import IfName

log = logging.getLogger("awgbot.agent.slots")

_AWAITED = "evt_gateway_answer_awaited"
_UNREAD = "evt_gateway_notices_unread"


def _thread(kind: str, variant: str, slot: int) -> str | None:
    tpl = events_load.catalog()[kind].resolved(variant).thread
    return None if tpl is None else tpl.key({"slot": {"id": int(slot)}}, variant)


def _withdraw(ctx: Ctx, slot: int) -> None:
    """О снятом слоте человеку на шлюзе ждать нечего: ни вопросов, ни непрочитанного."""
    threads = [_thread(_AWAITED, v, slot) for v in events_load.catalog()[_AWAITED].variants]
    threads.append(_thread(_UNREAD, "", slot))
    for t in threads:
        if t:
            ctx.events.withdraw(t)


def _link_gw_pub(ctx: Ctx, row: SlotRow) -> str:
    """Открытый ключ шлюзовой стороны линка со слов ядра; не узнать — пусто."""
    try:
        peers = ctx.peers.show(IfName(row.link_if))
    except (HostRefused, ApiError):
        return ""
    return str(peers[0].pub) if peers else ""


def _device_pub(ctx: Ctx, device: int) -> str:
    return next((str(w.public_key) for w in ctx.devices.wire() if int(w.device) == int(device)), "")


def _entry(ctx: Ctx, row: SlotRow, *, tail: bool) -> dict[str, Json]:
    rec: dict[str, Json] = {"slot": row.id, "link_gw_pub": _link_gw_pub(ctx, row),
                            "device_pub": _device_pub(ctx, row.device), "at": str(ctx.clock.moment())}
    if tail:
        rec["tail"] = {"link_if": row.link_if, "port": row.link_port, "cidr": row.link_cidr}
    return rec


def _journal_add(ctx: Ctx, rec: dict[str, Json]) -> None:
    edge = ctx.clock.now() - timedelta(days=REMOVED_KEEP_DAYS)
    kept: list[dict[str, Json]] = []
    for r in ctx.store.state.removed():
        if "tail" in r:
            kept.append(r)                                # хвост ещё не убран — запись нужна уборке
            continue
        try:
            if ctx.clock.parse(str(r.get("at"))) >= edge:
                kept.append(r)
        except ValueError:
            continue
    kept.append(rec)
    ctx.store.state.removed_put(kept)


def _forget(ctx: Ctx, row: SlotRow, rec: dict[str, Json]) -> None:
    """Строка слота и всё его состояние в базе — в транзакции вызывающего; история номера у маршрутизации — там же:
    номер свободен для следующего шлюза с этой фиксацией."""
    _journal_add(ctx, rec)
    ctx.store.rows.delete(row.id)
    ctx.store.state.forget_slot(row.id)
    ctx.traffic.get().forget(SlotId(row.id))
    _withdraw(ctx, row.id)


def remove(ctx: Ctx, slot: int) -> Removed:
    with ctx.live.lock:
        row = _slot.row_of(ctx, slot)
        name = _slot.device_name(ctx, row.device)
        first = _slot.first(ctx, row)
        try:
            ctx.traffic.get().release(SlotId(row.id))
        except (ApiError, HostRefused) as e:
            log.warning("slots: трафик со слота %s не уведён: %s", row.id, e)
            raise ApiError("failed", {"why": SWITCH}) from None
        rec = _entry(ctx, row, tail=False)               # ключ линка — до смены ключей и снятия линка
        ctx.parts.rekey.abort(SlotId(row.id))
        ctx.parts.link.drop(SlotId(row.id), row.link_if, row.link_port, row.link_cidr, first)
        with ctx.store.tx(immediate=True):
            _forget(ctx, row, rec)
            ctx.devices.gateway_put(DeviceId(row.device), False)
        last = not ctx.store.rows.all()
        ctx.live.forget(row.id)
    token_left = False
    try:
        ctx.secrets.drop(_tails.token_name(row.id))
    except OSError as e:
        log.warning("slots: токен бота снятого слота %s не убран: %s", row.id, e)
        token_left = True
    sid = SlotId(row.id)
    _slot.later("сессия сопряжения", lambda: ctx.parts.join.forget(sid))
    _slot.later("сессии канала", lambda: ctx.parts.channel.drop(sid))
    _slot.later("записи резолвера администратора", lambda: ctx.parts.gw.removed(sid, last))
    _slot.later("адреса в туннеле", lambda: ctx.parts.lan.ensure())
    if not first:
        _slot.later("файервол", lambda: ctx.filter.get().refresh())
    return Removed(device=DeviceId(row.device), name=name[:64], token_left=token_left)


def leaving(ctx: Ctx, device: DeviceId, archive: bool) -> None:
    """Исполнение `devices.Lifecycle.device_leaving` (в транзакции записи устройства)."""
    # замка переходов здесь нет: транзакция записи устройства уже держит замок базы, а снятие берёт их в обратном
    # порядке (замок переходов, затем база) — два замка навстречу друг другу встали бы
    row = ctx.store.rows.of_devices((int(device),))
    # отметка видна следующим уходам этой же транзакции, а снимается её откатом: снятие записи, откатившееся
    # после этой точки (сосед по уходу, удаление записи, коммит), не должно увести слот со второй записи пары позже
    ctx.live.leaving(int(device), ctx.store.after_rollback)
    if row is None or row.device != int(device):
        return
    stays = [int(d.id) for d in ctx.devices.pair(device)
             if int(d.id) != int(device) and not ctx.live.has_left(int(d.id))]
    with ctx.store.tx():
        if stays:
            ctx.store.rows.device_put(row.id, stays[0])
            return
        _forget(ctx, row, _entry(ctx, row, tail=True))
    ctx.live.forget(row.id)


__all__ = ["leaving", "remove"]
