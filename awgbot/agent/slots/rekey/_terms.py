"""_terms.py — смена ключей линка: сроки по такту живости, возврат на старте, отзыв администратором, снятие
перехода другим путём (уход слота, замена устройства), кому смену можно предложить.

Сроки (как в 4.2.0): сутки без ответа шлюза на приглашение — переход снят, шлюзу отзыв; `SWITCH_S` после `link_go` без `hello`
новым ключом — прежние ключи (шлюз найдёт их сам поиском); отказ шлюза держится строкой карточки сутки. Старт
посреди переключения: что стало со шлюзом, сервер знать не может — прежние ключи на место.
"""
from __future__ import annotations

import logging

from awgbot.agent.slots import _slot
from awgbot.agent.slots._ctx import Ctx
from awgbot.agent.slots.model import SlotId
from awgbot.agent.slots.rekey import _flow, _rec
from awgbot.proto import events as ev

log = logging.getLogger("awgbot.agent.slots")


def tick(ctx: Ctx, mem: _flow.Mem) -> None:
    """Шаг такта `slots.terms`: сроки, затем отзывы и `link_next` живым обычным сессиям (приглашение без ответа —
    повтором через `OFFER_RESEND_S`)."""
    cancels: list[tuple[int, str]] = []
    now = ctx.clock.now()
    for row in ctx.store.rows.all():
        with ctx.live.lock:
            rec = _rec.get(ctx, row.id)
            state = rec.get("state")
            if state in ("staged", "declined"):
                hours = _rec.DECLINED_HOURS if state == "declined" else _rec.OFFER_HOURS
                if _flow.age(ctx, now, rec.get("at"), 0) <= hours * 3600:
                    continue
                if state == "declined":
                    _rec.put(ctx, row.id, None)
                    continue
                _flow.step_quiet(ctx, row, "drop")
                rid = str(rec.get("id") or "")
                with ctx.store.tx():
                    _rec.put(ctx, row.id, None)
                    _rec.cancel_queue(ctx, row.id, rid)        # нет сессии — уйдёт при подключении
                    _rec.emit(ctx, ev.evt_gateway_rekey_expired, "", rec, row.id)
                cancels.append((row.id, rid))
            elif state == "switched" and _flow.age(ctx, now, rec.get("go_at"), _rec.SWITCH_S + 1) > _rec.SWITCH_S:
                _flow.step_quiet(ctx, row, "revert")
                with ctx.store.tx():
                    _rec.put(ctx, row.id, None)
                    _rec.cancel_queue(ctx, row.id, str(rec.get("id") or ""))
                    _rec.emit(ctx, ev.evt_gateway_rekey_failed, "timeout", rec, row.id)
                _rec.restarted(ctx, row.id, row.link_if)
    for slot, rid in cancels:
        if ctx.parts.channel.send(SlotId(slot), "link_cancel", {"id": rid}):
            _rec.cancel_done(ctx, slot, rid)
    for row in ctx.store.rows.all():
        if _slot.usable(ctx, row.id) and ctx.parts.channel.session_key(SlotId(row.id)) is not None:
            _flow.deliver(ctx, mem, row.id)               # отзывы после возврата — живым сессиям сразу


def boot(ctx: Ctx) -> None:
    """Шаг старта: переход, застигнутый посреди переключения, — прежние ключи на место."""
    for row in ctx.store.rows.all():
        with ctx.live.lock:
            rec = _rec.get(ctx, row.id)
            if rec.get("state") != "switched":
                continue
            _flow.step_quiet(ctx, row, "revert")
            with ctx.store.tx():
                _rec.put(ctx, row.id, None)
                _rec.cancel_queue(ctx, row.id, str(rec.get("id") or ""))
                _rec.emit(ctx, ev.evt_gateway_rekey_failed, "restart", rec, row.id)
        _rec.restarted(ctx, row.id, row.link_if)


def cancel(ctx: Ctx, mem: _flow.Mem, slot: int) -> None:
    """Отзыв администратором, пока сторона сервера не переключилась: новые ключи прочь (служба хоста не убрала —
    отказ, переход на месте), шлюзу — отзыв сейчас или при подключении. Смены нет или сервер уже на новых — ничего."""
    with ctx.live.lock:
        row = _slot.row_of(ctx, slot)
        rec = _rec.get(ctx, slot)
        state = rec.get("state")
        if state != "staged" and not (state == "switched" and not rec.get("committed")):
            return
        _flow.step(ctx, row, "drop")
        rid = str(rec.get("id") or "")
        with ctx.store.tx():
            _rec.put(ctx, slot, None)
            _rec.cancel_queue(ctx, slot, rid)
        mem.sent.pop(int(slot), None)
    log.info("slots: ключи линка слота %s — смена отозвана", slot)
    if ctx.parts.channel.send(SlotId(int(slot)), "link_cancel", {"id": rid}):
        _rec.cancel_done(ctx, slot, rid)


def abort(ctx: Ctx, mem: _flow.Mem, slot: int) -> None:
    """Ключи линка слота меняются другим путём (снятие слота, замена устройства): переход, если шёл, снимается
    вместе с новыми и отложенными ключами — иначе возврат по сроку поставил бы прежние поверх нового устройства.
    Служба хоста не убрала — `HostRefused`, переход на месте."""
    with ctx.live.lock:
        rec = _rec.get(ctx, slot)
        if not rec:
            return
        row = ctx.store.rows.get(int(slot))
        if row is not None and rec.get("state") != "declined":
            _flow.step(ctx, row, "drop")
        _rec.put(ctx, slot, None)
        mem.sent.pop(int(slot), None)
    log.info("slots: ключи линка слота %s — переход снят", slot)


def slots(ctx: Ctx) -> list[SlotId]:
    """Слоты, которым смену можно предложить каналом: на устройстве и пригодные."""
    return [SlotId(r.id) for r in ctx.store.rows.all() if r.device and _slot.usable(ctx, r.id)]


__all__ = ["abort", "boot", "cancel", "slots", "tick"]
