"""_close.py — закрытие заявки сопряжения: возврат линка, сроки, отмена.

Возврат (отмена, срок, третий неверный код, «ключи после кода не встали за час», отказ карантина при выдаче) —
сразу: новый слот — линк линка обвязки на новые случайные ключи (`link.slot_reset`), прочих — снят
(`link.slot_rollback`); строка слота и устройство, заведённые верным кодом, — прочь (история номера у маршрутизации —
той же транзакцией, портом `Traffic.forget`: номер снова свободен); замена — отложенные прежние
конфиги на место (`link.slot_join(revert)`), слот — прежнему устройству. Команда, выданная поверх недоведённой
(код принят, ключи не встали), возвращает и её (`_rec.undo`): слот — как до первой из них. Ничего не остаётся. Возврат не удался —
запись остаётся `closing`, такт повторяет его; человеку — честно, один раз на запись (`err_told`): в ответе операции
или событием `evt_gateway_join_failed{revert_failed}`, если неудачу заметил такт или закрытие сессии.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from functools import partial
from typing import Any, Literal, Mapping

from awgbot.agent.access.model import DeviceId
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.slots import _keylink, _slot
from awgbot.agent.slots._ctx import Ctx
from awgbot.agent.slots.join import _rec
from awgbot.agent.slots.model import Revert, SlotId
from awgbot.agent.wire.gwchan.kinds import Json
from awgbot.core.model import Ran
from awgbot.proto.errors import ApiError
from awgbot.proto.types import OS_TEXT_MAX, SysText, sys_text

log = logging.getLogger("awgbot.agent.slots")

_WIRE_WHY = {"cancel": "cancel", "code": "code", "expired": "expired", "stuck": "expired"}   # `kinds.JOIN_WHY`
_CLOSE = frozenset({"cancel", "code", "expired"})                                           # `model.JoinClose`


@dataclass(frozen=True)
class Back:
    """Неудачный шаг возврата: операция службы хоста, исход исполнителя (`refused` | `timeout`; пусто — отказ самой
    операции), код (`code` отказа или `end`), код причины, хвост вывода."""
    op: str
    end: str
    code: str
    why: str
    text: SysText


class _Ran(Exception):
    def __init__(self, op: str, ran: Ran[Any]) -> None:
        super().__init__(op)
        self.op, self.ran = op, ran


def _run(op: str, ran: Ran[Any]) -> None:
    if ran.end != "ok":
        raise _Ran(op, ran)


def back_of(e: BaseException) -> Back:
    if isinstance(e, _Ran):
        end = "timeout" if e.ran.end == "timeout" else "refused"
        return Back(op=e.op, end=end, code=end, why=str(e.ran.why or end), text=e.ran.text)
    if isinstance(e, HostRefused):
        r = e.refusal
        return Back(op=r.op, end="", code=r.code, why=r.why or r.code, text=r.detail)
    name = e.name if isinstance(e, ApiError) else "failed"
    return Back(op="", end="", code=name, why=name, text="")


def revert_view(back: Back | None) -> Revert:
    if back is None:
        return Revert(ok=True, end="", why="", text="")
    end: Literal["", "refused", "timeout"] = "refused" if back.end == "refused" else \
        "timeout" if back.end == "timeout" else ""
    return Revert(ok=False, end=end, why=(back.why if back.end else back.code)[:32], text=back.text)


def mark(ctx: Ctx, rec: Mapping[str, Json], why: str) -> bool:
    """Под замком: запись та же, что видел зовущий (номер и стадия), — помечена `closing` с причиной. `False` —
    код ввели, отменили или итог пришёл, пока шёл такт."""
    slot = _rec.num(rec, "slot")
    with ctx.live.lock:
        cur = _rec.get(ctx, slot)
        if cur.get("id") != rec.get("id") or cur.get("state") != rec.get("state"):
            return False
        cur.update(state="closing", why=why)
        _rec.put(ctx, slot, cur)
        return True


def drop_made(ctx: Ctx, rec: Mapping[str, Json]) -> None:
    """Устройство «Шлюз N», заведённое верным кодом, — прочь вместе с недоведённым сопряжением (в списке
    администратора не остаётся пира-сироты): откат составного действия. Не снялось — строка журнала: линк важнее."""
    for made in _rec.made(rec):
        _drop_device(ctx, made)


def _drop_device(ctx: Ctx, made: int) -> None:
    if ctx.store.rows.of_devices((made,)) is not None:
        return
    try:
        ctx.devices.get(DeviceId(made))
        if not ctx.devices.discard(DeviceId(made)):
            log.warning("slots: устройство %s, заведённое кодом, не снято", made)
    except ApiError as e:
        if e.data.get("why") != "no_device":
            log.warning("slots: устройство %s, заведённое кодом, не снято: %s", made, _keylink.api_why(e))


def _drop_new_row(ctx: Ctx, slot: int, rec: Mapping[str, Json]) -> None:
    """Строка нового слота, заведённая верным кодом, — прочь (сопряжение не доведено)."""
    row = ctx.store.rows.get(int(slot))
    if row is None:
        return
    try:
        ctx.parts.rekey.abort(SlotId(int(slot)))
    except (HostRefused, ApiError) as e:
        log.warning("slots: смена ключей недоведённого слота %s не снята: %s", slot, e)
    with ctx.store.tx():
        # трафик не уводится: ключ несущего обнуляет эта же транзакция, такт по коммиту выберет заново
        ctx.traffic.get().forget(SlotId(row.id))
        ctx.store.rows.delete(row.id)
        ctx.store.state.forget_slot(row.id)
        _rec.put(ctx, slot, rec)                          # запись заявки — до конца возврата
        ctx.devices.gateway_put(DeviceId(row.device), False)
    ctx.live.forget(row.id)
    _slot.later("сессии канала", lambda: ctx.parts.channel.drop(SlotId(int(slot))))


def _steps(ctx: Ctx, slot: int, rec: Mapping[str, Json]) -> None:
    link_if, port, cidr = str(rec.get("link_if") or ""), _rec.num(rec, "port"), str(rec.get("cidr") or "")
    link = _keylink.slot_link(ctx, slot, link_if, port, cidr)
    was = _rec.origin(rec)
    if was.get("kind") == "new":
        _drop_new_row(ctx, slot, rec)
        drop_made(ctx, rec)
        if link_if == _slot.base_link(ctx):
            _run("link.slot_reset", ctx.host.slot_reset(link))
        else:
            _run("link.slot_rollback", ctx.host.slot_rollback(link))
        return
    if ctx.parts.rekey.busy(SlotId(int(slot))):
        ctx.parts.rekey.abort(SlotId(int(slot)))          # смена после кода — снята
    _run("link.slot_join", ctx.host.slot_join(link, "revert"))
    row = ctx.store.rows.get(int(slot))
    prev = _rec.num(was, "prev_device")
    if row is not None and prev and row.device != prev and _alive(ctx, prev):
        # код был верный (устройство уже заменено), а ключи не встали: линк — прежнему устройству, слот — ему же
        with ctx.store.tx():
            _slot.device_gone(ctx, row.id)
            ctx.store.rows.device_put(row.id, prev)
            ctx.devices.gateway_put(DeviceId(row.device), False)
            ctx.devices.gateway_put(DeviceId(prev), True)
            _rec.put(ctx, slot, rec)
        _slot.later("сессии канала", lambda: ctx.parts.channel.drop(SlotId(int(slot))))
    drop_made(ctx, rec)
    _slot.later("адреса в туннеле и таблица слота", lambda: ctx.parts.lan.ensure())
    _slot.later("документы слотов", lambda: touch(ctx, None))


def touch(ctx: Ctx, slot: SlotId | None, *, role: bool = True) -> None:
    """Вход документа слота (`None` — всех) изменился: пересчитать, доставить шлюзам на связи, слово `role`."""
    ctx.parts.cfg.settle_deliver(slot)
    if role:
        ctx.parts.channel.role(slot)


def _alive(ctx: Ctx, device: int) -> bool:
    try:
        ctx.devices.get(DeviceId(device))
        return True
    except ApiError:
        return False


def revert(ctx: Ctx, mem: _rec.Mem, slot: int, why: str) -> Back | None:
    """Линк заявки — как был до неё; `None` — сделано, запись снята (события итога — той же транзакцией)."""
    with ctx.live.lock:
        rec = _rec.get(ctx, slot)
        if not rec.get("id"):
            return None
        mem.live.pop(int(slot), None)
        rec["state"] = "closing"
        rec.setdefault("why", why)
        _rec.put(ctx, slot, rec)
        try:
            _steps(ctx, slot, rec)
            back: Back | None = None
        except (_Ran, HostRefused, ApiError) as e:
            back = back_of(e)
            log.warning("slots: сопряжение слота %s — линк не возвращён (%s): %s %s", slot, why, back.op, back.why)
        if back is None:
            with ctx.store.tx():
                if _rec.get(ctx, slot).get("id") == rec.get("id"):
                    _rec.put(ctx, slot, None)
                _said(ctx, rec, str(rec.get("why") or why))
    if back is None:
        # линк заявки ушёл — слушатель на его адресе снимается сейчас, а не тактом живости
        _slot.later("слушатель канала", ctx.parts.channel.relisten)
    log.info("slots: сопряжение слота %s — %s (%s)", slot, "закрыто" if back is None else "возврат не удался", why)
    return back


def _said(ctx: Ctx, rec: Mapping[str, Json], why: str) -> None:
    """Итог закрытия: ход подключения — «закрыто» (чем); срок и «ключи не встали» — ещё и «не доведено»."""
    if why == "firewall":
        return                                            # команда не выдана: сообщения подключения не было
    _rec.progress(ctx, "closed", {**rec, "state": "closing"}, close=why if why in _CLOSE else None)
    if why == "expired":
        _rec.failed(ctx, "expired", rec, until=str(rec.get("expires") or "") or None)
    elif why == "stuck":
        _rec.failed(ctx, "stuck", rec)


def close(ctx: Ctx, mem: _rec.Mem, slot: int, why: str) -> Back | None:
    """Закрыть сразу: шлюзу живой сессии сопряжения — отказ (канал закрывает её сам), затем возврат линка."""
    mem.closing.add(int(slot))
    try:
        try:
            ctx.parts.channel.send(SlotId(int(slot)), "join_refused", {"why": _WIRE_WHY.get(why, "gone")})
        except Exception as e:                            # noqa: BLE001 — отказ не дошёл: линк всё равно назад
            log.info("slots: сопряжение слота %s — отказ шлюзу не ушёл: %s", slot, e)
        return revert(ctx, mem, slot, why)
    finally:
        mem.closing.discard(int(slot))


def told(ctx: Ctx, slot: int, join: str, back: Back | None, event: bool) -> None:
    """Неудача возврата сказана человеку — один раз на запись; `event` — событием (заметил такт или закрытие
    сессии), иначе ответом операции."""
    if back is None:
        return
    with ctx.live.lock:
        rec = _rec.get(ctx, slot)
        if rec.get("id") != join or rec.get("err_told"):
            return
        rec["err_told"] = 1
        with ctx.store.tx():
            _rec.put(ctx, slot, rec)
            if event:
                _rec.failed(ctx, "revert_failed", rec, op=back.op or "link.slot_join", code=back.code,
                            reason=back.why, os=sys_text(back.text or "", OS_TEXT_MAX) or None)


def closing(ctx: Ctx, mem: _rec.Mem, slot: int) -> None:
    """Запись `closing` без операции, которая её закрывает (срок в приветствии, такт): закрыть и сказать."""
    rec = _rec.get(ctx, slot)
    if rec.get("state") != "closing" or int(slot) in mem.closing:
        return
    back = close(ctx, mem, slot, str(rec.get("why") or "expired"))
    told(ctx, slot, str(rec.get("id") or ""), back, event=True)


def tick(ctx: Ctx, mem: _rec.Mem) -> None:
    """Шаг такта `slots.terms`: вышел срок — закрыть; `closing` — повторить возврат; код верный, а ключи за час
    не встали — откат; линк на постоянных ключах, а итога агента нет сутки — запись снять."""
    for rec in _rec.all_recs(ctx):
        slot, state = _rec.num(rec, "slot"), rec.get("state")
        if state in _rec.OPEN and _rec.expired(ctx, rec):
            if mark(ctx, rec, "expired"):
                closing(ctx, mem, slot)
        elif state == "closing":
            closing(ctx, mem, slot)
        elif state == "accepted" and _rec.older(ctx, rec.get("accepted_at") or rec.get("expires"), _rec.JOIN_TTL):
            if mark(ctx, rec, "stuck"):
                closing(ctx, mem, slot)
        elif state == "linked" and _rec.older(ctx, rec.get("linked_at") or rec.get("expires"), _rec.STALE_LINKED_S):
            stale = False
            with ctx.live.lock:
                cur = _rec.get(ctx, slot)
                if cur.get("id") == rec.get("id") and cur.get("state") == "linked":
                    stale = True
                    with ctx.store.tx():
                        _rec.put(ctx, slot, None)
                        _rec.failed(ctx, "stale", cur)
            if stale:                                     # заведённое кодами прежних команд слота — как у доведённого
                _slot.later("устройства прежних команд", partial(drop_made, ctx, cur))


__all__ = ["Back", "back_of", "close", "closing", "mark", "revert", "revert_view", "tick", "told", "touch"]
