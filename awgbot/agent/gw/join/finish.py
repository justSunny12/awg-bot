"""finish.py — конец сопряжения и отметки установки: полная обвязка на постоянных ключах, «доведено» серверу,
«установлен».

Полная обвязка (`finish`): фаза `keyed` (постоянные ключи закреплены) — `gw.host.install`: карантинная таблица
уходит, появляется юнит, строки которого дальше ведёт документ сервера. Обвязку ставит только этот такт и ставит,
пока не встанет: `ok` — фаза `linked`, причина снята; задание службы хоста не дождались (`retry`), такое же ещё идёт
(`busy`), служба хоста временно отказала, линк не прочитан или конфига линка нет — спросить снова не раньше
`INSTALL_RETRY_S` (такт, разбуженный раньше, ждёт; срок дальше `INSTALL_RETRY_S` — часы шагнули назад, ставить
сейчас); обвязка не встала (`failed`) — фаза остаётся `keyed`, причина `plumbing` с текстом в ходе терминала (память
процесса: круг повтора — ни одного коммита при любом хвосте вывода), и тот же вызов через `INSTALL_RETRY_S`.
Фаза `linked` при не вставшей обвязке была бы подделкой: документ сервера обвязку не ставит.

Конец сопряжения (`doc_applied`): первый документ сервера применён на постоянных ключах — бот для этого не нужен.
Отметка первого запуска — отсюда, а не от первого запуска процесса; обычное «установлен» не нужно — итог сервер узнаёт
словом `join_done` (уходит сейчас или первой обычной сессией, пока сервер не ответил `join_done_ok`; после ответа
запись остаётся в фазе `done` с отметкой `acked` — ход виден терминалу до следующей команды). Сопряжение кончилось в
этой сессии (отметка процесса `ended_here`, её снимает начало следующей обычной сессии) — её привет шёл без полей
копии настроек, и `join_done_ok` переподключает канал: копией обмениваются с новой сессии (прежний выпуск
перезапускал агента в конце сопряжения — первая сессия полного агента несла поля копии).

Шаг старта (`resume`): записан отказ сервера (`refused`) — подключения остановлены снова (`channel.hold(True)` —
память процесса канала); фаза `keyed` — просьба такта полной обвязки (сам шаг обвязку не ставит: она минутами
держала бы старт агента).

«Установлен» — один раз и только в первый час после первого запуска (шлюз, вышедший на связь спустя дни, «настроен»
не говорит), после снимка (серверу нужен бот шлюза из него) и не посреди сопряжения.
"""
from __future__ import annotations

from typing import Callable

from awgbot.agent.gw.host.model import Applied
from awgbot.agent.gw.join import conf
from awgbot.agent.gw.join.ctx import Ctx, log
from awgbot.agent.gw.join.model import INSTALL_RETRY_S, INSTALLED_WINDOW_S, OPEN
from awgbot.agent.gw.join.store import FIRST_START, INSTALLED_SENT, Rec
from awgbot.agent.kernel.host import HostRefused
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Moment, Port


def finish(ctx: Ctx) -> Moment | None:
    """Тело такта `gw.join.finish`. Замок сопряжения на время полной обвязки (минуты) не держится: приветствие канала
    его ждало бы; после любого ответа обвязки — фаза, причина и срок повтора, только если сопряжение то же."""
    st = ctx.store.join()
    if st.get("phase") != "keyed":
        return None
    wait = ctx.live.install_after - ctx.now()
    if 0 < wait <= INSTALL_RETRY_S:
        return ctx.clock.after(int(wait) + 1)             # прошлый вызов ещё ставится или был занят
    try:
        standing = ctx.host.link_conf()
    except (HostRefused, ApiError) as e:
        log.info("gateway: сопряжение — линк не прочитан, обвязку поставлю позже: %s", e)
        return _later(ctx)
    if standing is None:
        log.info("gateway: сопряжение — конфига линка нет, обвязку поставлю позже")
        return _later(ctx)
    port = st.get("channel_port")
    chan = Port(port) if isinstance(port, int) and not isinstance(port, bool) and port > 0 else None
    try:
        applied: Applied | None = ctx.host.install(chan, conf.install_env(standing.conf))
    except (ApiError, HostRefused):
        # наружу доходят только «занято» и временный отказ службы хоста: стойкий она сводит к `failed`
        applied = None
    state = applied.state if applied is not None else "busy"
    first = False
    with ctx.lock:
        # любой ответ сверяется с записью: пока ставили, могла прийти новая команда — её сопряжению ни фазы, ни
        # причины, ни срока повтора от чужой обвязки (её память процесса команда уже обнулила)
        cur = ctx.store.join()
        if cur.get("id") != st.get("id") or cur.get("phase") != "keyed":
            return None
        if state == "ok":
            rec: Rec = {k: v for k, v in cur.items() if k not in ("eph_priv", "eph_pub")}
            rec["phase"] = "linked"
            with ctx.store.tx():
                ctx.store.join_put(rec)
            ctx.live.reset()
        else:
            if applied is not None and state == "failed":
                # причина — в память процесса, ход терминала берёт её оттуда: запись не трогается
                first = not ctx.live.plumbing
                ctx.live.plumbing = str(applied.detail or applied.why)
            later = _later(ctx)
    if state == "ok":
        log.info("gateway: линк на постоянных ключах, обвязка поставлена — жду документ сервера AWG")
        return None
    if state == "retry":
        log.info("gateway: обвязка после сопряжения ещё ставится — спрошу снова")
    elif state == "failed":
        # первый отказ — предупреждение, следующие круги — сведения (иначе сутки отказа — строка в минуту)
        (log.warning if first else log.info)("gateway: обвязка после сопряжения не встала: %s — спрошу снова",
                                             ctx.live.plumbing)
    return later


def resume(ctx: Ctx, wake: Callable[[], None]) -> None:
    """Шаг старта. Отказ сервера в сопряжении записан (`refused`) — подключения остановлены и после перезапуска
    агента: остановка — память процесса канала, без этого шага шлюз снова стучался бы по ключам токена до новой
    команды. Фаза `keyed` — просьба такта полной обвязки (`wake`): ключи закреплены до перезапуска, а коммита,
    который разбудил бы такт, больше не будет."""
    phase = ctx.store.join().get("phase")
    if phase == "refused":
        ctx.channel.hold(True)
    elif phase == "keyed":
        wake()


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
    """Начало обычной сессии (после очереди и снимка): «установлен», конец сопряжения. Привет этой сессии уже
    прошёл — сопряжение в ней не кончалось: отметка `ended_here` снята."""
    ctx.live.ended_here = False
    st = ctx.store.join()
    if st.get("phase") not in OPEN:
        _installed(ctx)
    if st.get("phase") == "done" and not st.get("acked"):
        _send_done(ctx, str(st.get("id") or ""))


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


def note_first_start(ctx: Ctx) -> None:
    """Шаг старта: база от установщика — отметка первого запуска (повторные запуски её не двигают). Обновлённый со
    старой версии агент отметки не получает: иначе первый запуск после обновления сошёл бы за установку."""
    if ctx.store.text(FIRST_START):
        return
    with ctx.store.tx():
        ctx.store.put_text(FIRST_START, str(ctx.clock.moment()))


__all__ = ["doc_applied", "finish", "note_first_start", "opened", "resume"]
