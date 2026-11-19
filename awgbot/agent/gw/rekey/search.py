"""search.py — такт перехода (сроки, отсчёт после переключения, поиск рабочего конфига) и фиксация по ответу сервера.

Поиск: линк мёртв по тому же признаку, что у монитора (`gw.host.link().alive` — рукопожатие не старше порога
обвязки), двумя замерами подряд — двумя фактами такта обвязки с разными моментами, оба не раньше последней постановки
конфига (факт, снятый до неё, о другом конфиге). Тогда пробуем второй конфиг, шаг удваивается от и до
`SEARCH_STEP_S`; сутки (`SEARCH_S`) вышли — закрываемся, только если линк явно жив, иначе ищем дальше. Факт «не
узнать» ничего не решает.

Живой конфиг линка — ни прежний, ни новый (линк поставило новое подключение командой): переход вытеснен — снимается
молча, свои конфиги поверх чужого линка не кладутся.
"""
from __future__ import annotations

from typing import Final

from awgbot.agent.gw.rekey import events as ev
from awgbot.agent.gw.rekey import flow, link
from awgbot.agent.gw.rekey.ctx import Ctx, log
from awgbot.agent.gw.rekey.model import SEARCH_S, SEARCH_STEP_S, SWITCH_S
from awgbot.agent.gw.rekey.store import NEXT, PREV, Rec
from awgbot.agent.kernel.host import HostRefused
from awgbot.proto.errors import ApiError

DECLINED_KEEP_S: Final = 24 * 3600      # метка отказа держится столько: повтор того же номера — отказ без вопроса


def _num(st: Rec, key: str, default: float = 0.0) -> float:
    v = st.get(key)
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else default


def step(ctx: Ctx) -> None:
    """Тело такта `gw.rekey.step`. Замок перехода занят (идёт `link_go`, ответ сервера, ответ человека) — шаг
    пропускается, не ждёт."""
    if not ctx.lock.acquire(blocking=False):
        return
    try:
        st = ctx.store.rec()
        if not st:
            return
        before = dict(st)
        _step(ctx, st, ctx.now())
        if st != before and ctx.store.rec() == before:
            ctx.store.put(st)                              # писать — только изменившееся и не снятое шагом
    finally:
        ctx.lock.release()


def _step(ctx: Ctx, st: Rec, now: float) -> None:
    phase = st.get("phase")
    if phase == "declined":
        if now - _num(st, "at", now) > DECLINED_KEEP_S:
            ctx.store.clear()
        return
    if phase in ("asked", "ready"):
        if now - _num(st, "at", now) > SEARCH_S:
            # сервер так и не повёл переход (через сутки он снимает его и сам) — снимаем: иначе в чате висели бы
            # живые кнопки
            with ctx.store.tx():
                ctx.store.clear()
                if phase == "asked":
                    ctx.ask.closed("link", "expired")
                if st.get("auto"):
                    log.info("смена ключей линка: смена без вопроса снята — сервер её не повёл")
                else:
                    ctx.events.emit(ev.WITHDRAWN, "expired")
        return
    if phase not in ("switched", "back"):
        return
    if link.displaced(ctx):
        log.info("смена ключей линка: линк поставлен заново (новое подключение) — прежняя смена снята")
        ctx.store.clear()
        return
    if phase == "switched":
        _switched(ctx, st, now)
    else:
        _back(ctx, st, now)


def _switched(ctx: Ctx, st: Rec, now: float) -> None:
    if st.get("pending"):
        if flow.settle(ctx, st):
            return
        if now - _num(st, "go_at", now) > SWITCH_S:
            # конфиг перехода так и не встал (обвязка занята весь срок): переходу конец, серверу отказ
            flow.fail(ctx, st, "busy")
        return
    if now - _num(st, "switched_at", now) <= SWITCH_S:
        return
    # ответа сервера нет — назад на прежние и ищем
    got, _applied, detail = link.put(ctx, ctx.store.text(PREV), st.get("auto") == "join")
    if got == "wait":
        return                                             # обвязка занята — возврат повторит следующий такт
    if got == "failed":
        log.warning("смена ключей линка: прежний конфиг линка не встал: %s", detail)
    _search(st, "prev", now)
    if st.get("auto"):
        log.warning("смена ключей линка: новые ключи (без вопроса) не поднялись — вернул прежние")
        return
    with ctx.store.tx():
        ctx.store.put(st)
        ctx.events.emit(ev.FAILED)


def _search(st: Rec, current: str, now: float) -> None:
    first = SEARCH_STEP_S[0]
    st.update(phase="back", current=current, search_until=now + SEARCH_S, interval=first, next_try=now + first,
              tried_at=now)
    st.pop("dead_at", None)


def _back(ctx: Ctx, st: Rec, now: float) -> None:
    try:
        lk = ctx.host.link()
    except (HostRefused, ApiError) as e:
        log.info("смена ключей линка: факты линка не прочитаны: %s", e)
        return
    if lk.handshake == "unknown":
        return
    if now > _num(st, "search_until") and lk.alive:
        ctx.store.clear()                                  # сутки вышли, линк явно жив — второй конфиг не нужен
        return
    try:
        seen = ctx.clock.parse(str(lk.at)).timestamp()
    except ValueError:
        return
    if seen < _num(st, "tried_at"):
        return                                             # факт снят до постановки нынешнего конфига
    if lk.alive:
        st.pop("dead_at", None)
        return
    first = st.get("dead_at")
    if not isinstance(first, (int, float)) or isinstance(first, bool):
        st["dead_at"] = seen                               # первый замер «мёртв»
        return
    if seen <= float(first) or now < _num(st, "next_try"):
        return
    other = "next" if st.get("current") == "prev" else "prev"
    interval = int(_num(st, "interval", SEARCH_STEP_S[0]))
    got, _applied, detail = link.put(ctx, ctx.store.text(NEXT if other == "next" else PREV),
                                     st.get("auto") == "join")
    if got == "wait":
        return
    if got == "failed":
        log.warning("смена ключей линка: конфиг линка (%s) не встал: %s", other, detail)
        st["next_try"] = now + interval                    # не дёргать линк каждый такт
        return
    grown = min(interval * 2, SEARCH_STEP_S[1])
    st.update(current=other, interval=grown, next_try=now + grown, tried_at=now)
    st.pop("dead_at", None)
    log.info("смена ключей линка: линк молчит — пробую %s конфиг", "новый" if other == "next" else "прежний")


# ── ответ сервера в новой сессии ─────────────────────────────────────────────
def answered(ctx: Ctx) -> None:
    """Первое подписанное слово сервера в новой обычной сессии: выбор закреплён. Ответ сервера пришёл на новых
    ключах — прежний конфиг не нужен, метка выпуска поднимается (файлы до смены несут прежние ключи); на прежних —
    переход снят (о возврате человек уже знает со срока переключения). Итог — `link_done` серверу; человеку —
    «линк на новых ключах», если переход был с вопросом."""
    with ctx.lock:
        st = ctx.store.rec()
        phase = st.get("phase")
        if phase not in ("switched", "back"):
            return
        on_new = link.live_is_next(ctx)
        if on_new is None:                                 # конфиг не узнать — по записи перехода
            on_new = (phase == "switched" and not st.get("pending")) or st.get("current") == "next"
        rid = str(st.get("id") or "")
        with ctx.store.tx():
            ctx.store.clear()
            if on_new and not st.get("auto"):
                ctx.events.emit(ev.SWITCHED)
    if on_new:
        try:
            ctx.host.issued_raise(ctx.clock.moment())
        except (HostRefused, ApiError) as e:
            log.warning("смена ключей линка: метка выпуска не поднята: %s", e)
        log.info("смена ключей линка: сервер ответил на новых ключах — переход закреплён")
    else:
        log.info("смена ключей линка: сервер ответил на прежних ключах — переход снят")
    try:
        ctx.channel.send("link_done", {"id": rid, "ok": bool(on_new), "keys": "new" if on_new else "old"})
    except Exception as e:                                 # noqa: BLE001 — итог для журнала сервера; фиксация — `hello`
        log.warning("смена ключей линка: итог серверу не ушёл: %s", e)


__all__ = ["DECLINED_KEEP_S", "answered", "step"]
