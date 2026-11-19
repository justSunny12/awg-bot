"""finish.py — конец сопряжения и отметки установки: полная обвязка на постоянных ключах, «доведено» серверу,
«установлен», токен пометки устройства.

Полная обвязка (`finish`): смена ключей этого сопряжения закреплена (`gw.rekey.state()` — `fixed`, см.
`session.fixed`) и живой конфиг линка уже не на ключах токена, фаза ещё `accepted` — `gw.host.install`: карантинная
таблица уходит, появляется юнит, строки которого дальше ведёт документ сервера. Задание службы хоста не дождались
(`retry`), такое же ещё идёт (`busy`) или служба хоста временно отказала — спросить снова не раньше
`INSTALL_RETRY_S` (такт, разбуженный раньше, ждёт); обвязка не встала — фаза `linked` всё равно (документ сервера
перевыставит обвязку), причина — в ходе.

Конец сопряжения (`doc_applied`): первый документ сервера применён на постоянных ключах — бот для этого не нужен.
Отметка первого запуска — отсюда, а не от первого запуска процесса; обычное «установлен» не нужно — итог сервер узнаёт
словом `join_done` (уходит сейчас или первой обычной сессией, пока сервер не ответил `join_done_ok`; после ответа
запись остаётся в фазе `done` с отметкой `acked` — ход виден терминалу до следующей команды). Сопряжение кончилось в
этой сессии (отметка процесса `ended_here`, её снимает начало следующей обычной сессии) — её привет шёл без полей
копии настроек, и `join_done_ok` переподключает канал: копией обмениваются с новой сессии (прежний выпуск
перезапускал агента в конце сопряжения — первая сессия полного агента несла поля копии).

Шаг старта (`resume`): записан отказ сервера (`refused`) — подключения остановлены снова (`channel.hold(True)` —
память процесса канала); иначе — полная обвязка, если перезапуск пришёлся между фиксацией ключей и ею.

«Установлен» — один раз и только в первый час после первого запуска (шлюз, вышедший на связь спустя дни, «настроен»
не говорит), после снимка (серверу нужен бот шлюза из него) и не посреди сопряжения. Токен пометки — в начале каждой
обычной сессии и при смене пометки устройства по фактам такта обвязки.
"""
from __future__ import annotations

from typing import Final

from awgbot.agent.gw.join import conf
from awgbot.agent.gw.join.ctx import Ctx, log
from awgbot.agent.gw.join.model import INSTALL_RETRY_S, INSTALLED_WINDOW_S
from awgbot.agent.gw.join.session import fixed
from awgbot.agent.gw.join.store import FIRST_START, INSTALLED_SENT, Rec
from awgbot.agent.kernel.host import HostRefused, later
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Moment, Port

CLAIMABLE: Final = ("unmarked", "foreign", "unconfirmed")
OPEN: Final = ("pairing", "accepted", "linked")


def finish(ctx: Ctx) -> Moment | None:
    """Тело такта `gw.join.finish` (и шага старта: перезапуск между фиксацией и обвязкой). Замок сопряжения на время
    полной обвязки (минуты) не держится: приветствие канала его ждало бы; запись — только если сопряжение то же."""
    st = ctx.store.join()
    if st.get("phase") != "accepted":
        return None
    wait = ctx.live.install_after - ctx.now()
    if wait > 0:
        return ctx.clock.after(int(wait) + 1)             # прошлый вызов ещё ставится или был занят
    try:
        if not fixed(ctx, st, ctx.rekey.state()):
            return None                                   # смена ключей ещё не закреплена — её итог разбудит такт
        standing = ctx.host.link_conf()
    except (HostRefused, ApiError) as e:
        log.info("gateway: сопряжение — линк не прочитан, обвязку поставлю позже: %s", e)
        return _later(ctx)
    if standing is None or conf.live_pub(standing.conf) in ("", str(st.get("tok_pub") or "")):
        return None                                       # линк ещё на ключах токена
    port = st.get("channel_port")
    chan = Port(port) if isinstance(port, int) and not isinstance(port, bool) and port > 0 else None
    try:
        applied = ctx.host.install(chan, conf.install_env(standing.conf))
    except ApiError as e:
        if e.name == "busy":
            return _later(ctx)
        raise
    except HostRefused as e:
        if later(e.refusal):
            return _later(ctx)
        raise
    if applied.state == "retry":
        log.info("gateway: обвязка после сопряжения ещё ставится — спрошу снова")
        return _later(ctx)
    if applied.state == "failed":
        log.warning("gateway: обвязка после сопряжения не применилась: %s %s", applied.why, applied.detail)
    with ctx.lock:
        cur = ctx.store.join()
        if cur.get("id") != st.get("id") or cur.get("phase") != "accepted":
            return None                                   # пока ставили, пришла новая команда
        rec: Rec = {k: v for k, v in cur.items() if k not in ("eph_priv", "eph_pub")}   # пара отслужила
        rec["phase"] = "linked"
        if applied.state == "failed":
            rec.update(why="plumbing", detail=applied.detail)
        with ctx.store.tx():
            ctx.store.join_put(rec)
        ctx.live.reset()
    log.info("gateway: линк на постоянных ключах, обвязка поставлена — жду документ сервера AWG")
    return None


def resume(ctx: Ctx) -> None:
    """Шаг старта. Отказ сервера в сопряжении записан (`refused`) — подключения остановлены и после перезапуска
    агента: остановка — память процесса канала, без этого шага шлюз снова стучался бы по ключам токена до новой
    команды. Иначе — тот же шаг, что такт полной обвязки (перезапуск между фиксацией ключей и обвязкой)."""
    if ctx.store.join().get("phase") == "refused":
        ctx.channel.hold(True)
        return
    finish(ctx)


def _later(ctx: Ctx) -> Moment:
    """Полную обвязку спросить снова не раньше `INSTALL_RETRY_S`: задание службы хоста идёт само, второй вызов до
    срока ничего не ускорит."""
    ctx.live.install_after = ctx.now() + INSTALL_RETRY_S
    return ctx.clock.after(INSTALL_RETRY_S)


def doc_applied(ctx: Ctx) -> bool:
    with ctx.lock:
        st = ctx.store.join()
        if st.get("phase") != "linked":
            return False
        now = str(ctx.clock.moment())
        with ctx.store.tx():
            if not ctx.store.text(FIRST_START):
                ctx.store.put_text(FIRST_START, now)
            ctx.store.put_text(INSTALLED_SENT, now)
            ctx.store.join_put({**st, "phase": "done"})
        # привет этой сессии шёл без полей копии настроек: на `join_done_ok` в этой же сессии — новая сессия
        ctx.live.ended_here = True
        jid = str(st.get("id") or "")
    log.info("gateway: первый документ сервера AWG применён — сопряжение доведено")
    _send_done(ctx, jid)
    return True


def _send_done(ctx: Ctx, jid: str) -> None:
    if not jid:
        return
    try:
        ctx.channel.send("join_done", {"id": jid})
    except Exception as e:                                # noqa: BLE001 — уйдёт первой обычной сессией
        log.warning("gateway: конец сопряжения серверу не ушёл: %s", e)


def opened(ctx: Ctx) -> None:
    """Начало обычной сессии (после очереди и снимка): «установлен», конец сопряжения, токен пометки. Привет этой
    сессии уже прошёл — сопряжение в ней не кончалось: отметка `ended_here` снята."""
    ctx.live.ended_here = False
    st = ctx.store.join()
    if st.get("phase") not in OPEN:
        _installed(ctx)
    if st.get("phase") == "done" and not st.get("acked"):
        _send_done(ctx, str(st.get("id") or ""))
    try:
        ctx.live.mark = ctx.host.plumbing().mark
    except Exception as e:                                # noqa: BLE001 — пометка не узнана: решит токен ниже
        log.info("gateway: пометка устройства не прочитана: %s", e)
    _claim(ctx)


def _installed(ctx: Ctx) -> None:
    if ctx.store.text(INSTALLED_SENT):
        return
    first = ctx.store.text(FIRST_START)
    if not first:
        return
    try:
        age = ctx.now() - ctx.clock.parse(first).timestamp()
    except ValueError:
        return
    if age > INSTALLED_WINDOW_S:
        return
    try:
        sent = ctx.channel.send("installed", {})
    except Exception as e:                                # noqa: BLE001 — попробует следующая сессия часа
        log.warning("gateway: «установлен» серверу не ушёл: %s", e)
        return
    if sent:
        with ctx.store.tx():
            ctx.store.put_text(INSTALLED_SENT, str(ctx.clock.moment()))


def _claim(ctx: Ctx) -> None:
    """Токен пометки «я шлюз с таким аплинком» — если сервер шлюз не пометил (решает `gw.host.claim`)."""
    try:
        token = ctx.host.claim()
    except (HostRefused, ApiError) as e:
        log.info("gateway: токен пометки не собран: %s", e)
        return
    if token:
        try:
            ctx.channel.send("claim", {"token": token})
        except Exception as e:                            # noqa: BLE001 — уйдёт следующей сессией
            log.info("gateway: токен пометки не ушёл: %s", e)


def mark_changed(ctx: Ctx) -> Moment | None:
    """Тело такта `gw.join.claim` (будит коммит `gw.host` — факты такта обвязки): пометка устройства сменилась при
    живой обычной сессии — токен пометки снова, без пересылки руками."""
    try:
        state = ctx.channel.state()
        if not state.online or state.joining:
            return None
        mark = ctx.host.plumbing().mark
    except Exception as e:                                # noqa: BLE001 — не узнать: решит следующий такт
        log.info("gateway: пометка устройства не прочитана: %s", e)
        return None
    if mark == ctx.live.mark:
        return None
    ctx.live.mark = mark
    if mark in CLAIMABLE:
        _claim(ctx)
    return None


def note_first_start(ctx: Ctx) -> None:
    """Шаг старта: база от установщика — отметка первого запуска (повторные запуски её не двигают). Обновлённый со
    старой версии агент отметки не получает: иначе первый запуск после обновления сошёл бы за установку."""
    if ctx.store.text(FIRST_START):
        return
    with ctx.store.tx():
        ctx.store.put_text(FIRST_START, str(ctx.clock.moment()))


__all__ = ["CLAIMABLE", "OPEN", "doc_applied", "finish", "mark_changed", "note_first_start",
           "opened", "resume"]
