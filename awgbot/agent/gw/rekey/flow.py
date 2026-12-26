"""flow.py — переход ключей линка по словам сервера: приглашение, отзыв, переключение.

Переход ключей — два генерала: подтверждение может потеряться ровно в момент переключения. Таймеры этого не решают,
поэтому решает сервер, а шлюз держит оба конфига и ищет рабочий (`search.py`): после переключения без ответа сервера
`SWITCH_S` — назад на прежние и поиск. Первый же подписанный ответ сервера в новой сессии закрепляет выбор, а какие
ключи работают, решает живой конфиг линка, а не запись перехода.

Приглашение, прошедшее проверку ключей, сразу `ready` — человека шлюз не спрашивает: смену заводит и ведёт сервер.
Из `ready` (`link_go` не пришёл) поиска нет: сервер на новых ключах может оказаться только в своём сроке после
`link_go` и сам вернётся на прежние раньше, чем шлюз заметит мёртвый линк; поиск отсюда уводил бы шлюз на ключи,
которых у сервера уже нет. Вернувшись, сервер шлёт `link_cancel` — `ready` снимается.

Тот же номер, что уже принят (сессия упала между приглашением и ответом), — ответ своим состоянием; тот же номер
после отказа — отказ. `auto` хранится как прислано: `i1` — переход линка на I1 пользователей сервера, `join` —
ключи после кода сопряжения (конфиг перехода берёт пира из новых, вытесняет другую смену, фиксация — портом
`JoinSide.fixed()`); итоговых событий у смены с `auto` нет. Причина отказа хранится в метке: повтор получает тот
же код. Другая смена посреди переключения или поиска — отказ;
кроме ключей подключения командой: они вытесняют её (очередь ответов прошлому серверу к этому времени уже сняла сама
команда подключения — `gw.join.begin`).
"""
from __future__ import annotations

from typing import Final

from awgbot.agent.gw.rekey import conf as cf
from awgbot.agent.gw.rekey import events as ev
from awgbot.agent.gw.rekey import link
from awgbot.agent.gw.rekey.ctx import Ctx, log
from awgbot.agent.gw.rekey.model import Auto
from awgbot.agent.gw.rekey.store import NEXT, PREV, Rec
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.wire.gwchan.check import CfgRefused
from awgbot.agent.wire.gwchan.check_conf import check_link_rekey
from awgbot.agent.wire.gwchan.kinds import Body
from awgbot.agent.wire.gwchan.reasons import RekeyWhy
from awgbot.agent.wire.gwchan.wgconf import Parsed, WgConfError, parse
from awgbot.proto.errors import ApiError
from awgbot.proto.types import sys_text

AUTO: Final[tuple[Auto, ...]] = ("i1", "join")
BUSY_PHASES: Final = ("switched", "back")       # переход дошёл до переключения: другая смена — отказ


# ── приглашение ──────────────────────────────────────────────────────────────
def next_in(ctx: Ctx, body: Body) -> None:
    """`link_next`: проверить, сохранить — сразу `ready`; сервер узнаёт состояние ответом `link_ack`."""
    rid = str(body.get("id") or "")
    if not rid:
        return
    with ctx.lock:
        text = str(body.get("conf") or "")
        if body.get("box") and not text:
            opened = ctx.join.get().open(str(body["box"])) if ctx.join.bound else None
            if opened is None:
                log.warning("смена ключей линка: ящик новых ключей сессии сопряжения не принят")
                link.reply(ctx, rid, "declined", "conf", key="box")
                return
            text = opened.conf
        st = ctx.store.rec()
        phase = st.get("phase")
        if st.get("id") == rid:
            if phase == "declined":
                link.reply(ctx, rid, "declined", link.declined_why(st))
                return
            if phase in ("ready", "switched"):
                link.reply(ctx, rid, "ready")
                return
        auto = str(body.get("auto") or "")
        displace = auto == "join" and phase in BUSY_PHASES
        if phase in BUSY_PHASES and not displace:
            link.reply(ctx, rid, "declined", "busy")
            return
        try:
            standing = ctx.host.link_conf()
        except (HostRefused, ApiError) as e:
            # не узнать ≠ отказ: сервер повторит `link_next` новой сессией, а отказ снял бы его переход целиком
            log.warning("смена ключей линка: стоящий конфиг линка не прочитан — отвечу позже: %s", e)
            return
        if standing is None:
            link.reply(ctx, rid, "declined", "conf", key="standing")
            return
        try:
            parsed = check_link_rekey(text, standing.conf)
        except CfgRefused as e:
            log.warning("смена ключей линка: новые ключи не прошли проверку: %s %s", e.code, dict(e.data))
            link.reply(ctx, rid, "declined", "conf", key=str(e.data.get("key") or ""))
            return
        _take(ctx, st, rid, auto, parsed, displace)


def _take(ctx: Ctx, st: Rec, rid: str, auto: str, parsed: Parsed, displace: bool) -> None:
    rec: Rec = {"id": rid, "fp": cf.key_print(parsed), "at": ctx.now(), "phase": "ready"}
    if auto in AUTO:
        rec["auto"] = auto
    if displace:
        log.info("смена ключей линка: ключи подключения командой вытесняют прежнюю смену")
    elif st.get("phase") == "ready":
        log.info("смена ключей линка: прежняя смена %s заменена новой", st.get("id"))
    with ctx.store.tx():
        ctx.store.put(rec)
        ctx.store.put_text(NEXT, cf.text(parsed))
        ctx.store.put_text(PREV, "")
    log.info("смена ключей линка: новые ключи приняты%s — жду переключения", f" ({auto})" if auto in AUTO else "")
    link.reply(ctx, rid, "ready")


# ── отзыв сервером ───────────────────────────────────────────────────────────
def cancel(ctx: Ctx, body: Body) -> None:
    """`link_cancel`: сервер отозвал (срок вышел, отменили на сервере). Метка отказа — просто снимается."""
    with ctx.lock:
        st = ctx.store.rec()
        if not st.get("id") or st.get("id") != str(body.get("id") or ""):
            return
        phase = st.get("phase")
        if phase == "declined":
            ctx.store.clear()
            return
        if phase != "ready":
            return
        ctx.store.clear()
        log.info("смена ключей линка: смена %s отозвана сервером", st.get("id"))   # об отзыве говорит сервер


# ── переключение ─────────────────────────────────────────────────────────────
def go(ctx: Ctx, body: Body) -> None:
    """`link_go`: переключиться на новые ключи. Конфиг перехода — стоящий с ключами, PSK и обфускацией из
    приглашения; прежний — в `prev`; фаза `switched` пишется ДО применения (перезапуск посреди — тот же отсчёт и
    поиск). Встал — сессия на прежних ключах закрывается, ответ сервер получит в новой сессии. Обвязка занята —
    постановку повторит такт. Не встал — отказ серверу и итог человеку. Стоящий конфиг не прочитан из-за временного
    отказа службы хоста (перезапуск, занята) — ничего не тронуто: переход остаётся `ready` без отказа и без итога
    человеку. Сервер `link_go` не повторяет и сам до своего срока переход не отзывает (администратор сервера —
    может): через свой срок переключения он возвращается на прежние ключи и шлёт `link_cancel` (`ready`
    снимается), новую смену заводит заново.

    Тот же номер в `switched` или `back` — молча: переход уже исполняется, его исход сервер узнает в новой сессии;
    отказ здесь заставил бы сервер вернуть прежние ключи посреди переключения. `declined{unknown}` — только чужому
    номеру или фазе, где переключаться нечего."""
    rid = str(body.get("id") or "")
    with ctx.lock:
        st = ctx.store.rec()
        if st.get("phase") in BUSY_PHASES and st.get("id") == rid:
            log.info("смена ключей линка: повтор переключения %s — переход уже исполняется", rid)
            return
        if st.get("phase") != "ready" or st.get("id") != rid:
            # ничего не трогали — человеку говорить не о чем, серверу — отказ
            link.reply(ctx, rid, "declined", "unknown")
            return
        joining = st.get("auto") == "join"
        try:
            standing = ctx.host.link_conf()
        except (HostRefused, ApiError) as e:
            if link.transient(e):
                log.warning("смена ключей линка: стоящий конфиг линка не прочитан — переключение не начато; сервер в "
                            "свой срок вернёт прежние ключи и отзовёт смену: %s", e)
                return
            fail(ctx, st, "host", sys_text(str(e)))
            return
        if standing is None:
            fail(ctx, st, "conf")
            return
        try:
            merged = cf.merge(standing.conf, parse(ctx.store.text(NEXT)), peer_from_new=joining)
        except WgConfError as e:
            fail(ctx, st, "conf", sys_text(f"{e.why} {e.where}"))
            return
        st.update(phase="switched", go_at=ctx.mark("go_at"), switched_at=ctx.mark("switched_at"), pending=True)
        with ctx.store.tx():
            ctx.store.put_text(PREV, standing.conf)
            ctx.store.put_text(NEXT, cf.text(merged))
            ctx.store.put(st)
        settle(ctx, st, check_live=False)


def settle(ctx: Ctx, st: Rec, *, check_live: bool = True) -> bool:
    """Поставить конфиг перехода (фаза `switched`, конфиг ещё не встал). Ответ — дальше ждать нечего (встал или
    отказ); `False` — повторит такт (обвязка занята, исход прошлой постановки неизвестен).

    Исход постановки решает живой конфиг линка, а не ответ: служба хоста — отдельный процесс, и после срока вызова
    или обрыва скрипт дорабатывает сам. Поэтому повтор (`check_live`: такт, перезапуск агента посреди постановки)
    сначала сверяет живой конфиг — уже стоит новый — переключение состоялось, второй раз вслепую не ставится; и отказ
    постановки — тоже: стоит новый — ведётся как переключение (запись для возврата цела); не узнать — повтор тактом;
    отказ серверу и стирание конфигов перехода — только когда живой конфиг прежний."""
    if check_live and link.live_is_next(ctx):
        log.warning("смена ключей линка: новый конфиг линка уже стоит — постановка прошлого раза дошла")
        _switched(ctx, st)
        return True
    got, applied, detail = link.put(ctx, ctx.store.text(NEXT), st.get("auto") == "join")
    if got == "wait":
        log.info("смена ключей линка: обвязка занята или исход неизвестен — переключение повторит такт")
        return False
    if got == "failed":
        on_new = link.live_is_next(ctx)
        if on_new:
            log.warning("смена ключей линка: постановка ответила отказом, но стоит новый конфиг — веду как "
                        "переключение: %s", detail)
            _switched(ctx, st)
            return True
        if on_new is None:
            log.warning("смена ключей линка: постановка ответила отказом, живой конфиг не прочитан — повторит "
                        "такт: %s", detail)
            return False
        log.warning("смена ключей линка: новые ключи не встали: %s", detail)
        fail(ctx, st, link.why_of(applied), detail)
        return True
    _switched(ctx, st)
    return True


def _switched(ctx: Ctx, st: Rec) -> None:
    """Конфиг перехода стоит: отсчёт срока ответа сервера и переподключение. Срок — от конца применения: постановка
    могла ждать замка применения минуты."""
    st.update(pending=False, switched_at=ctx.mark("switched_at"))
    ctx.store.put(st)
    log.info("смена ключей линка: линк переключён на новые ключи — переподключаюсь, жду ответа сервера")
    link.reconnect(ctx)


def fail(ctx: Ctx, st: Rec, why: RekeyWhy, detail: str = "") -> None:
    """Переключение не вышло: метка отказа, отказ серверу; человеку — итог, если смена не `auto`."""
    rid = str(st.get("id") or "")
    with ctx.store.tx():
        link.decline(ctx, st, why)
        if not st.get("auto"):
            ctx.events.emit(ev.FAILED)
    if st.get("auto"):
        log.warning("смена ключей линка: новые ключи (%s) не поднялись — остаюсь на прежних", st.get("auto"))
    link.reply(ctx, rid, "declined", why, detail)


__all__ = ["AUTO", "BUSY_PHASES", "cancel", "fail", "go", "next_in", "settle"]
