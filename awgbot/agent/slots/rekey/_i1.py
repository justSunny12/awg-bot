"""_i1.py — I1 живым линкам: смена ключей без вопроса (`auto = i1`), когда I1 шлюзовой стороны линка не тот, что у
основного интерфейса AWG сервера, — и когда его там нет, и когда I1 сервера сменили на хосте.

Бот этот I1 не создаёт и не меняет: его задают на хосте руками; линк берёт его только на шлюзовую сторону (шаг
`link.slot_rekey(stage, i1)`). Строки нет или она пустая — линк без I1.

Условие слота: пригоден, на связи, смены ключей нет ни у кого, набор обновлений не идёт и ни один шлюз не посреди
команды обновления или возврата (пропавший — не дольше 15 минут от обрыва; после неудавшегося отката набора — до
ответа шлюза или «🔁 Повторить»), сопряжения нет, служба хоста не отвечает «идёт установка» (не узнать — тоже
ждём: «не узнать» — не «свободна»). Попытка — в случайный момент окна от того, как слот попал в план; по одному слоту
за раз, резервные раньше активного (следующий ждёт, пока предыдущий не встал). Не встало — повтор через сутки со
сдвигом; после трёх неудач карточка говорит «не встало трижды» (`I1.retrying`, `tries`). План слота —
`gwlink_i1_N`: `{want, next_at, tries, rid}`.
"""
from __future__ import annotations

import logging
import random
from datetime import timedelta
from typing import Final

from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.slots import _slot
from awgbot.agent.slots._ctx import Ctx
from awgbot.agent.slots.model import I1, SLOTS_MAX, SlotId
from awgbot.agent.slots.rekey import _flow, _rec
from awgbot.agent.slots.store import SlotRow
from awgbot.agent.wire.gwchan.kinds import Json
from awgbot.proto import events as ev
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Moment

log = logging.getLogger("awgbot.agent.slots")

READ_FAIL_BACKOFF_S: Final = 600           # I1 сервера не прочитался — такт не спрашивает снова раньше (4.2.0)
WINDOW_S: Final = (30 * 60, 6 * 3600)      # первая попытка — в случайный момент окна (4.2.0)
RETRY_S: Final = 24 * 3600                 # повтор после неудачи (4.2.0) …
RETRY_JITTER: Final = 0.4                  # … со сдвигом ±40 %
RECHECK_S: Final = 3600                    # I1 линка, правленый руками мимо записей слота, такт заметит не позже
_JOIN_LIVE: Final = frozenset({"waiting", "connected", "accepted", "closing"})


def plan(ctx: Ctx, slot: int) -> dict[str, Json]:
    return ctx.store.state.obj("gwlink_i1", int(slot))


def plan_put(ctx: Ctx, slot: int, p: dict[str, Json] | None) -> None:
    ctx.store.state.put_json("gwlink_i1", p or None, int(slot))


def _later(ctx: Ctx, seconds: float) -> str:
    return str(ctx.clock.moment(ctx.clock.now() + timedelta(seconds=int(seconds))))


def _due(ctx: Ctx, moment: Json) -> bool:
    return ctx.clock.passed(str(moment or ""))


def state(ctx: Ctx, slot: int) -> I1:
    """Строка I1 карточки слота по плану (без службы хоста): плана нет — стоит (или у сервера I1 нет — везти
    нечего); план с неудачами — `retrying`; иначе довоз назначен."""
    p = plan(ctx, slot)
    tries = p.get("tries")
    n = tries if isinstance(tries, int) and not isinstance(tries, bool) and tries > 0 else 0
    nxt = p.get("next_at")
    at = Moment(str(nxt)) if isinstance(nxt, str) and nxt else None
    if not p:
        return I1(state="server_none" if ctx.store.state.text("gw_i1_none_told") else "set", tries=0, next_at=None)
    return I1(state="retrying" if n else "waiting", tries=n, next_at=at)


def _failed(ctx: Ctx, row: SlotRow, p: dict[str, Json], why: str) -> None:
    """Попытка не встала (или не начата) — неудача в счёт, повтор через сутки."""
    tries = p.get("tries")
    p["tries"] = (tries if isinstance(tries, int) and not isinstance(tries, bool) else 0) + 1
    p["rid"] = ""
    p["next_at"] = _later(ctx, random.uniform(RETRY_S * (1 - RETRY_JITTER), RETRY_S * (1 + RETRY_JITTER)))
    plan_put(ctx, row.id, p)
    log.info("slots: I1 линка слота %s — %s (неудач %s), повтор через сутки", row.id, why, p["tries"])


def _blocked(ctx: Ctx) -> bool:
    """Переход на I1 не начинать: идёт набор обновлений, какой-либо шлюз посреди команды обновления или возврата
    вне хода, идёт сопряжение или установка (не узнать — тоже)."""
    try:
        releases = ctx.releases.get()
        if releases.running() or releases.in_flight():
            return True
    except ApiError:
        return True
    for n in range(1, SLOTS_MAX + 1):
        head = ctx.store.state.join_head(n)
        if head is not None and head.state in _JOIN_LIVE:
            return True
    try:
        return ctx.host.installing()
    except HostRefused:
        return True


def _active(ctx: Ctx) -> int | None:
    try:
        got = ctx.traffic.get().active()
    except ApiError:
        return None
    return None if got is None else int(got)


def _mark(ctx: Ctx, row: SlotRow) -> tuple[str, ...]:
    """Что меняет шлюзовую сторону линка шагами агента: сам линк и устройство, запись смены ключей (стадия, итог,
    отзыв), заявка сопряжения слота. Отметка сменилась — прочитанный I1 больше не верен."""
    return (str(row.link_if), str(row.device), ctx.store.state.text("gwlink_rekey", row.id) or "",
            ctx.store.state.text("gw_join", row.id) or "")


def _link_i1(ctx: Ctx, mem: _flow.Mem, row: SlotRow) -> tuple[bool, str]:
    """I1 шлюзовой стороны глазами такта: секрет линка читается заново, когда сменилась отметка записи (`_mark`) или
    прочитанному больше `RECHECK_S`; иначе — прочитанное. Не прочитано — память слота снята."""
    mark, now = _mark(ctx, row), ctx.monotonic()
    got = mem.link_i1.get(row.id)
    if got is not None and got[0] == mark and now - got[1] < RECHECK_S:
        return True, got[2]
    ok, cur = _flow.link_i1(ctx, row)
    if ok:
        mem.link_i1[row.id] = (mark, now, cur)
    else:
        mem.link_i1.pop(row.id, None)
    return ok, cur


def tick(ctx: Ctx, mem: _flow.Mem) -> None:
    """Шаг такта `slots.terms`: только план и стадия; `link_next` — живой сессии сразу."""
    ok, want = _flow.server_i1(ctx, mem, cached=True, backoff_s=READ_FAIL_BACKOFF_S)
    if not ok:
        return
    active = _active(ctx)
    rows = sorted(ctx.store.rows.all(), key=lambda r: (r.id == active, r.id))   # резервные, активный последним
    for gone in set(mem.link_i1) - {r.id for r in rows}:
        del mem.link_i1[gone]                             # слот снят — его прочитанный I1 больше никому не нужен
    busy = any(_rec.active(ctx, r.id) for r in rows)      # смена ключей идёт (своя или ручная) — ждём итога
    lost = False                                          # какой-то линк только что остался без I1, который у него был
    queued = False                                        # слот раньше по порядку ждёт своей попытки
    for row in rows:
        if not _slot.usable(ctx, row.id):
            continue
        p = plan(ctx, row.id)
        if p.get("rid") and _rec.active(ctx, row.id):
            continue                                      # смена, начатая планом, ещё идёт: итог решит фиксация
        got, cur = _link_i1(ctx, mem, row)
        if not got or not row.device:
            continue
        if cur == want:
            if p:
                lost = lost or not want                   # план «снять I1» закончен: у линка он был
                plan_put(ctx, row.id, None)
                if p.get("rid"):
                    log.info("slots: I1 линка слота %s — на I1 интерфейса AWG сервера", row.id)
            continue
        if p.get("want") != want:
            # новый план (или I1 сервера сменили — прежние неудачи не о нём)
            p = {"want": want, "next_at": _later(ctx, random.uniform(*WINDOW_S)), "tries": 0}
            plan_put(ctx, row.id, p)
        if p.get("rid"):
            head = ctx.store.state.join_head(row.id)
            if head is not None:
                p.pop("rid", None)                        # смену сняло сопряжение слота — не неудача линка
                plan_put(ctx, row.id, p)
                continue
            _failed(ctx, row, p, "смена ключей не встала")
        if ctx.parts.channel.session_key(SlotId(row.id)) is None:
            continue                                      # не на связи — никого не держит
        if queued or busy:
            continue                                      # по одному слоту: следующий ждёт
        queued = True
        if not _due(ctx, p.get("next_at")) or _blocked(ctx):
            continue
        try:
            rec = _flow.stage(ctx, mem, row.id, auto="i1")
        except (HostRefused, ApiError, _flow.NoI1) as e:
            _failed(ctx, row, p, f"смена ключей не начата: {type(e).__name__}")
            continue
        p["rid"] = str(rec.get("id") or "")
        plan_put(ctx, row.id, p)
        busy = True
        log.info("slots: I1 линка слота %s — смена ключей ради I1 начата", row.id)
        _flow.deliver(ctx, mem, row.id)
    _none_note(ctx, want, lost)


def _none_note(ctx: Ctx, want: str, lost: bool) -> None:
    """«У интерфейса сервера I1 нет» — один раз без звука, когда I1 пропал и линк остался без него; пока у линка ещё
    стоит прежний — молчим: его снимет смена ключей. Не было никогда (свежий сервер I1 не заводит) — не потеря, и
    говорить не о чем. I1 у сервера появился — отметка снимается."""
    told = bool(ctx.store.state.text("gw_i1_none_told"))
    if want:
        if told:
            ctx.store.state.drop("gw_i1_none_told")
        return
    if told or not lost:
        return
    with ctx.store.tx():
        ctx.store.state.put("gw_i1_none_told", "1")
        ctx.events.emit(ev.evt_gateway_link_i1_missing, "", {})


__all__ = ["READ_FAIL_BACKOFF_S", "RECHECK_S", "RETRY_JITTER", "RETRY_S", "WINDOW_S", "plan", "state",
           "tick"]
