"""begin.py — подключение командой (установщик шлюза `--join` через `tools/join.py`): разбор токена, линк на его
ключах в карантине, запись сопряжения; ход для терминала.

Агент один и тот же до и после сопряжения: перезапуска нет. Токен с вышедшим сроком — отказ до первого действия.
Повтор той же команды (тот же номер, ход уже идёт) линк не трогает — ответ ход; исключение — фаза `pairing`, а
интерфейса линка на хосте нет (линк по токену ставится без юнита и после перезагрузки хоста сам не встаёт): линк
по токену ставится заново, запись и эфемерная пара те же, попытка подключения — сразу. Новая команда, чей линк встал:
очередь ответов прошлому серверу и его висящие вопросы — прочь (одной транзакцией с записью сопряжения: вопрос
прежнего сервера, на который ответили посреди сопряжения, применил бы его значение и ушёл ответом новому), подключения снова разрешены (после отказа сервера они стояли) и попытка —
сразу; смена ключей прошлого подключения, дошедшая до переключения, снимается сама: её живой конфиг больше не стоит
(`gw.rekey`). Команда, чей линк не поднялся, ничего не меняет.

Токен — секрет: ни в журнал, ни в отказы, ни в запись (в записи — то, без чего не вести сопряжение, и открытый ключ).
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Final

from awgbot.agent.gw.join import conf
from awgbot.agent.gw.join.ctx import Ctx, log
from awgbot.agent.gw.join.model import OPEN, PHASES, JoinWhy, Phase, Progress
from awgbot.agent.gw.join.store import Rec
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.wire.gwchan import jointoken
from awgbot.agent.wire.gwchan.doc import LinkConf
from awgbot.agent.wire.token import TokenError
from awgbot.proto import release as own_release
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Moment, Port

WHYS: Final[tuple[JoinWhy, ...]] = ("", "expired", "refused", "version", "link", "plumbing")
GOING: Final[tuple[Phase, ...]] = (*OPEN, "done")      # ход идёт — повтор той же команды линк не трогает


def ver(text: str) -> tuple[int, ...]:
    try:
        return tuple(int(x) for x in str(text).split("."))
    except ValueError:
        return ()


def begin(ctx: Ctx, token: str) -> Progress:
    try:
        tok = jointoken.decode(jointoken.find(token) or token)
    except TokenError as e:
        raise ApiError("invalid", {"why": "token", "check": e.why}) from None
    if ctx.now() > tok.expires:
        raise ApiError("failed", {"why": "expired"})
    if ver(tok.version) < ver(own_release.LINE):
        # выпуск, названный сервером, ниже своей линии — сервер другой (прежней) линии: сопряжения нет
        raise ApiError("failed", {"why": "version", "need": own_release.LINE})
    with ctx.lock:
        st = ctx.store.join()
        if st.get("id") == tok.join_id and st.get("phase") in GOING:
            if st.get("phase") == "pairing" and _link_gone(ctx):
                _relink(ctx, tok)
            got = progress(ctx)
            assert got is not None                        # запись только что прочитана
            return got
        if ctx.rekey.busy():
            log.info("gateway: смена ключей прошлого подключения будет снята — линк ставит новая команда")
        port = Port(tok.channel_port) if tok.channel_port else None
        applied = ctx.host.quarantine_put(LinkConf(conf=conf.token_link(tok)), port)
        if applied.state != "ok":
            log.warning("gateway: линк по команде подключения не поднялся: %s", applied.detail)
            raise ApiError("failed", {"why": "link", "detail": applied.detail})
        rec: Rec = {"id": tok.join_id, "slot": int(tok.slot), "version": tok.version, "expires": int(tok.expires),
                    "host": tok.host, "link_port": int(tok.link_port), "channel_port": int(tok.channel_port),
                    "phase": "pairing", "name": ""}
        with ctx.store.tx():
            ctx.store.join_put(rec)
            ctx.channel.queue_drop()                      # ответы были прошлому серверу
            for past in ctx.past.get():                   # и вопросы — тоже его
                past.forget()
        ctx.live.reset()
        # подключения разрешены (после прошлого отказа они стояли); сессия со старым сервером, если ещё жива, —
        # прочь, попытка — сразу
        ctx.channel.hold(False)
        ctx.channel.reconnect()
    log.info("gateway: линк до сервера AWG поднят по команде подключения (слот %s) — жду ответа", tok.slot)
    got = progress(ctx)
    assert got is not None
    return got


def _link_gone(ctx: Ctx) -> bool:
    """Интерфейса линка на хосте нет (живой обход): линк по токену ставится без юнита и после перезагрузки хоста сам
    не встаёт. Служба хоста не ответила — «не узнать», а не «нет»: повтор линк не трогает."""
    try:
        return ctx.host.probe().link.handshake == "absent"
    except (HostRefused, ApiError) as e:
        log.info("gateway: линк сопряжения не прочитан — повтор команды его не трогает: %s", e)
        return False


def _relink(ctx: Ctx, tok: jointoken.JoinToken) -> None:
    """Повтор той же команды, а линка по токену на хосте нет: линк заново, запись и эфемерная пара — те же (код на
    экране тот же), попытка подключения — сразу."""
    port = Port(tok.channel_port) if tok.channel_port else None
    applied = ctx.host.quarantine_put(LinkConf(conf=conf.token_link(tok)), port)
    if applied.state != "ok":
        log.warning("gateway: линк по команде подключения не поднялся: %s", applied.detail)
        raise ApiError("failed", {"why": "link", "detail": applied.detail})
    ctx.channel.reconnect()
    log.info("gateway: линка сопряжения на хосте не было — поднят снова по той же команде (слот %s)", tok.slot)


def until_of(ctx: Ctx, st: Rec) -> Moment | None:
    exp = st.get("expires")
    if not isinstance(exp, int) or isinstance(exp, bool) or exp <= 0:
        return None
    return ctx.clock.moment(datetime.fromtimestamp(exp, timezone.utc))


def progress(ctx: Ctx) -> Progress | None:
    """Ход для терминала. Фаза `keyed` и отказ полной обвязки в памяти процесса — `plumbing` с его текстом. В
    сопряжении: сервер другой линии (канал закрыл сессию с «нужен выпуск X») — `version`
    с нужным выпуском; срок токена вышел, а код не подтверждён — `expired`."""
    st = ctx.store.join()
    phase = st.get("phase")
    if not st or phase not in PHASES:
        return None
    ph = next(p for p in PHASES if p == phase)
    why: JoinWhy = next((w for w in WHYS if w == st.get("why")), "")
    need = str(st.get("need") or "")
    live = ctx.live
    code = live.code if ph == "pairing" else ""
    detail = str(st.get("detail") or "")
    if ph == "keyed" and live.plumbing:
        why, detail = "plumbing", live.plumbing
    if ph == "pairing":
        try:
            state = ctx.channel.state()
        except Exception as e:                            # noqa: BLE001 — не узнать: ход без причины
            log.info("gateway: состояние канала не прочитано: %s", e)
            state = None
        if state is not None and state.need:
            why, need = "version", str(state.need)
        elif ctx.now() > float(str(st.get("expires") or 0)):
            why = "expired"
    return Progress(phase=ph, code=code, tries_left=live.left if ph == "pairing" else None,
                    until=until_of(ctx, st), id=str(st.get("id") or "")[:16], why=why,
                    refused_why=str(st.get("refused_why") or "")[:16], need=need[:24], detail=detail[:300])


__all__ = ["GOING", "WHYS", "begin", "progress", "until_of", "ver"]
