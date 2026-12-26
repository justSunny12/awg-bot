"""search.py — такт перехода (сроки, отсчёт после переключения, поиск рабочего конфига) и фиксация по ответу сервера.

Поиск: рукопожатие линка читается живьём (`gw.host.link_peer()`) не чаще `DEAD_STEP_S` (шаг замера); линк мёртв по
суждению `gw.host` (`LinkPeer.alive`: рукопожатия не было или оно старше порога «линк жив», того же, что у монитора)
или интерфейса линка в ядре нет — двумя замерами подряд: один «мёртвый» замер линк не переставляет. Тогда, когда
подошёл срок шага, пробуем второй конфиг; шаг удваивается от и до `SEARCH_STEP_S`; сутки (`SEARCH_S`) вышли —
закрываемся, только если линк явно жив, иначе ищем дальше. Замер «не узнать» ничего не решает. Момент замера —
в памяти процесса, не в записи перехода: запись переписывается, только когда меняется существенное (первый «мёртвый»
замер, смена конфига, конец поиска).

Живой конфиг линка — ни прежний, ни новый (линк поставило новое подключение командой): переход вытеснен — снимается
молча, свои конфиги поверх чужого линка не кладутся. Живой конфиг — секрет (сверка идёт по закрытому ключу: документ
вправе сменить в линке всё, кроме ключей), поэтому сверка — не чаще шага замера и ещё раз прямо перед постановкой
своего конфига.

Незавершённая постановка конфига перехода (`pending`: обвязка была занята, исход неизвестен, агент перезапустился
посреди) после срока ответа сервера от `link_go` заново не ставится: сервер за свой срок уже вернулся на прежние
ключи. Живой конфиг новый или не узнать — возврат на прежний и поиск; прежний — переходу конец, серверу отказ.

Фиксация перехода после кода сопряжения (`auto = join`) на новых ключах записи не оставляет: факт сообщается порту
`JoinSide.fixed()` в транзакции снятия перехода — либо переход снят и сопряжение знает, что ключи закреплены, либо
ни того ни другого. Своих сроков и часов у факта нет.
"""
from __future__ import annotations

from awgbot.agent.gw.rekey import events as ev
from awgbot.agent.gw.rekey import flow, link
from awgbot.agent.gw.rekey.ctx import Ctx, log
from awgbot.agent.gw.rekey.model import (DEAD_STEP_S, DECLINED_KEEP_S, SEARCH_S, SEARCH_STEP_S,
                                         SWITCH_S, READY_KEEP_S)
from awgbot.agent.gw.rekey.store import NEXT, PREV, Rec
from awgbot.agent.kernel.host import HostRefused
from awgbot.proto.errors import ApiError


def _num(st: Rec, key: str, default: float = 0.0) -> float:
    v = st.get(key)
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else default


def step(ctx: Ctx) -> None:
    """Тело такта `gw.rekey.step`. Замок перехода занят (идёт слово сервера или его ответ в новой сессии) — шаг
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
    if phase == "ready":
        if now - _num(st, "at", now) > READY_KEEP_S:
            # сервер так и не повёл переход (через сутки он снимает его и сам и говорит о сроке сам) — снимаем:
            # иначе обновление шлюза ждало бы `link_go`, которого не будет
            ctx.store.clear()
            log.info("смена ключей линка: смена %s снята за сроком — сервер её не повёл", st.get("id"))
        return
    if phase not in ("switched", "back"):
        return
    if phase == "switched":
        _switched(ctx, st, now)
    else:
        _back(ctx, st, now)


def _displaced(ctx: Ctx, *, force: bool = False) -> bool:
    """Переход вытеснен (см. шапку) — снят молча. Сверка — не чаще `DEAD_STEP_S`, кроме `force` (сейчас будет
    поставлен свой конфиг)."""
    if not force and ctx.conf_at is not None and ctx.monotonic() - ctx.conf_at < DEAD_STEP_S:
        return False
    ctx.conf_at = ctx.monotonic()
    if not link.displaced(ctx):
        return False
    log.info("смена ключей линка: линк поставлен заново (новое подключение) — прежняя смена снята")
    ctx.store.clear()
    return True


def _switched(ctx: Ctx, st: Rec, now: float) -> None:
    if st.get("pending"):
        if ctx.since(st, "go_at") > SWITCH_S:
            _late(ctx, st, now)
            return
        if not _displaced(ctx, force=True):
            flow.settle(ctx, st)
        return
    if ctx.since(st, "switched_at") <= SWITCH_S:
        _displaced(ctx)
        return
    if _displaced(ctx, force=True):
        return
    _return(ctx, st, now)


def _late(ctx: Ctx, st: Rec, now: float) -> None:
    """Постановка конфига перехода не завершилась за срок ответа сервера от `link_go` (см. шапку): новый заново не
    ставится."""
    if _displaced(ctx, force=True):
        return
    on_new = link.live_is_next(ctx)
    if on_new is False:
        # конфиг перехода так и не встал (обвязка занята весь срок): переходу конец, серверу отказ
        flow.fail(ctx, st, "busy")
        return
    log.warning("смена ключей линка: постановка новых ключей не завершилась в срок — возвращаю прежние")
    _return(ctx, st, now)


def _return(ctx: Ctx, st: Rec, now: float) -> None:
    """Ответа сервера нет — назад на прежние и ищем."""
    got, _applied, detail = link.put(ctx, ctx.store.text(PREV), st.get("auto") == "join")
    if got == "wait":
        return                                             # обвязка занята — возврат повторит следующий такт
    if got == "failed":
        log.warning("смена ключей линка: прежний конфиг линка не встал: %s", detail)
    _search(ctx, st, "prev", now)
    if st.get("auto"):
        log.warning("смена ключей линка: новые ключи (%s) не поднялись — вернул прежние", st.get("auto"))
        return
    with ctx.store.tx():
        ctx.store.put(st)
        ctx.events.emit(ev.FAILED)


def _search(ctx: Ctx, st: Rec, current: str, now: float) -> None:
    first = SEARCH_STEP_S[0]
    st.update(phase="back", current=current, search_until=now + SEARCH_S, interval=first, next_try=now + first)
    if st.get("pending"):
        st["pending"] = False                              # возврат после незавершённой постановки
    st.pop("dead_at", None)
    ctx.read_at = None                                     # конфиг сменился — первый замер сразу


def _back(ctx: Ctx, st: Rec, now: float) -> None:
    if ctx.read_at is not None and ctx.monotonic() - ctx.read_at < DEAD_STEP_S:
        return                                             # замер — не чаще шага: два подряд не ближе его
    ctx.read_at = ctx.monotonic()
    if _displaced(ctx):
        return
    alive = link.handshake(ctx)
    if alive is None:
        return                                             # не узнать — замера нет
    if alive:
        st.pop("dead_at", None)
        if now > _num(st, "search_until"):
            ctx.store.clear()                              # сутки вышли, линк явно жив — второй конфиг не нужен
        return
    if "dead_at" not in st:
        st["dead_at"] = now                                # первый замер «мёртв»
        return
    if 0 < _num(st, "next_try") - now <= SEARCH_STEP_S[1]:     # дальше шага — часы перевели назад: срок не держит
        return
    other = "next" if st.get("current") == "prev" else "prev"
    interval = int(_num(st, "interval", SEARCH_STEP_S[0]))
    if _displaced(ctx, force=True):
        return
    got, _applied, detail = link.put(ctx, ctx.store.text(NEXT if other == "next" else PREV),
                                     st.get("auto") == "join")
    if got == "wait":
        return
    if got == "failed":
        log.warning("смена ключей линка: конфиг линка (%s) не встал: %s", other, detail)
        st["next_try"] = now + interval                    # не дёргать линк каждый такт
        return
    grown = min(interval * 2, SEARCH_STEP_S[1])
    st.update(current=other, interval=grown, next_try=now + grown)
    st.pop("dead_at", None)
    ctx.read_at = None
    log.info("смена ключей линка: линк молчит — пробую %s конфиг", "новый" if other == "next" else "прежний")


# ── ответ сервера в новой сессии ─────────────────────────────────────────────
def _follow(ctx: Ctx, st: Rec, on_new: bool) -> None:
    """Пока сессия открывалась, такт сменил стоящий конфиг: сервер ответил на одних ключах, а стоят другие. Закреплять
    нечего — сервер мог уже убрать свои прежние ключи; линк — назад на те, на которых он ответил, и новая сессия.
    Запись перехода и оба конфига целы: не встало сейчас — доведёт поиск."""
    log.warning("смена ключей линка: сервер ответил на %s ключах, а стоят другие — возвращаю их",
                "новых" if on_new else "прежних")
    got, _applied, detail = link.put(ctx, ctx.store.text(NEXT if on_new else PREV), st.get("auto") == "join")
    now = ctx.now()
    if got == "ok" and on_new:
        st.update(phase="switched", pending=False, switched_at=ctx.mark("switched_at"))
    else:
        if got == "failed":
            log.warning("смена ключей линка: конфиг линка не встал: %s", detail)
        # стоит не тот конфиг, на котором ответил сервер, — следующий шаг поиска сразу пробует второй
        now_new = on_new if got == "ok" else not on_new
        _search(ctx, st, "next" if now_new else "prev", now)
        st["next_try"] = now
    ctx.store.put(st)
    link.reconnect(ctx)


def answered(ctx: Ctx) -> None:
    """Первое подписанное слово сервера в новой обычной сессии: выбор закреплён — по ключу самой сессии, а не по
    стоящему конфигу (`_follow`). Ответ сервера пришёл на новых
    ключах — прежний конфиг не нужен, метка выпуска поднимается (файлы до смены несут прежние ключи), о переходе после
    кода сопряжения узнаёт порт `JoinSide.fixed()` в той же транзакции; на прежних — переход снят (о возврате человек
    уже знает со срока переключения). Итог — `link_done` серверу; человеку — «линк на новых ключах», если смена не
    `auto`."""
    with ctx.lock:
        st = ctx.store.rec()
        phase = st.get("phase")
        if phase not in ("switched", "back"):
            return
        stands = link.live_is_next(ctx)
        on_new = link.session_is_next(ctx)
        if on_new is not None and stands is not None and on_new != stands:
            _follow(ctx, st, on_new)
            return
        if on_new is None:
            on_new = stands
        if on_new is None:                                 # конфиг не узнать — по записи перехода
            on_new = (phase == "switched" and not st.get("pending")) or st.get("current") == "next"
        rid = str(st.get("id") or "")
        with ctx.store.tx():
            if on_new and st.get("auto") == "join":
                # закреплено в сопряжении: один коммит владельцев `gw.rekey` и `gw.join` — он же будит полную обвязку.
                # Порт — до первой записи: замок сопряжения берётся раньше замка записи базы, как у всех писателей
                # `gw.join` (иначе новая команда подключения под замком сопряжения ждёт базу, а фиксация — её замок)
                if ctx.join.bound:
                    ctx.join.get().fixed()
                else:
                    log.warning("смена ключей линка: переход после кода сопряжения закреплён, а порта сопряжения нет — "
                                "фаза сопряжения не сдвинута")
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


__all__ = ["answered", "step"]
