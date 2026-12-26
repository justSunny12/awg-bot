"""link.py — общие шаги перехода: ответ серверу, постановка конфига линка, метка отказа, переподключение, живой
конфиг линка.

Постановка конфига (`put`): конфиг уходит `gw.host.link_switch` как есть; та ждёт замок применения процесса, а
«обвязка занята» (`busy{applying}`) приходит только от службы хоста — тогда шаг повторяется следующим тактом, как и
при временном отказе службы хоста и при неизвестном исходе (`retry{unknown}`). Скрипт отказал — он сам вернул прежний
конфиг линка; переключение на новые ключи всё равно сверяет живой конфиг (`flow.settle`): отказ мог прийти и о
постановке, которую служба хоста довела после срока вызова.

Переподключение после переключения: TCP по линку переживает переподъём интерфейса, а фиксация на обеих сторонах ждёт
новой сессии (приветствие новым ключом и первое слово сервера в ней), поэтому сессию на прежних ключах шлюз закрывает
своей рукой — `gw.channel.reconnect()` (попытка — сразу; остановку подключений не трогает).

Живое рукопожатие (`handshake`): поиск рабочего конфига читает пир линка у ядра сейчас (`gw.host.link_peer()`), а не
факты такта монитора (минута на замер): жив ли линк, решает `gw.host` своим порогом (`LinkPeer.alive` — тот же, что у
монитора); «мёртв» — рукопожатия не было или оно старше порога, а также интерфейса линка в ядре нет или пир у него не
один (`link_peer()` — `None`: возврат не поднял интерфейс — это и есть мёртвый линк); «не узнать» (служба хоста не
ответила или отказала иначе) — замера нет.
"""
from __future__ import annotations

from typing import Literal, cast, get_args

from awgbot.agent.gw.host.model import Applied
from awgbot.agent.gw.rekey.conf import priv_of
from awgbot.agent.gw.rekey.ctx import Ctx, log
from awgbot.agent.gw.rekey.store import NEXT, PREV, Rec
from awgbot.agent.kernel.host import HostRefused, later
from awgbot.agent.wire.envelope import channel_key, key_print
from awgbot.agent.wire.gwchan.doc import LinkConf
from awgbot.agent.wire.gwchan.kinds import Json
from awgbot.agent.wire.gwchan.reasons import Reason, RekeyWhy, pack_reason
from awgbot.proto.errors import ApiError, HostCode, HostRefusal
from awgbot.proto.types import sys_text

Put = Literal["ok", "wait", "failed"]


def reply(ctx: Ctx, rid: str, state: Literal["ready", "declined"], why: RekeyWhy | None = None,
          detail: str = "", key: str = "") -> bool:
    """`link_ack` серверу сейчас. Сессии нет — не уходит: сервер повторит `link_next` тем же номером в новой
    сессии, и шлюз ответит своим состоянием."""
    body: dict[str, Json] = {"id": rid, "state": state}
    if why is not None:
        body["why"] = pack_reason("rekey", Reason(why, k=key, d=detail))
    try:
        return ctx.channel.send("link_ack", body)
    except Exception as e:                                # noqa: BLE001 — ответ не ушёл: сервер повторит
        log.warning("смена ключей линка: ответ серверу не ушёл: %s", e)
        return False


def put(ctx: Ctx, conf_text: str, joining: bool) -> tuple[Put, Applied | None, str]:
    """Поставить конфиг линка: (`ok` | `wait` — повторить позже: обвязка занята или исход постановки неизвестен
    (`retry{unknown}`) | `failed` — не встал, прежний на месте; итог, текст системы)."""
    try:
        applied = ctx.host.link_switch(LinkConf(conf=conf_text), joining=joining)
    except ApiError as e:
        if e.name == "busy":
            return "wait", None, ""
        return "failed", None, sys_text(str(e.data.get("detail") or e.name))
    except HostRefused as e:
        if later(e.refusal):
            return "wait", None, ""
        return "failed", None, sys_text(e.refusal.detail or e.refusal.why or e.refusal.code)
    if applied.state == "retry":
        # исход постановки неизвестен (конфиг мог встать): запись перехода не стираем, шаг повторит такт
        log.warning("смена ключей линка: исход постановки неизвестен: %s", applied.detail)
        return "wait", applied, applied.detail
    if applied.state != "ok":
        return "failed", applied, applied.detail
    return "ok", applied, ""


def declined_why(st: Rec) -> RekeyWhy | None:
    """Код причины из метки отказа; метка без кода (прежнего вида) или код вне перечня — `None` (ответ без причины,
    сервер прочтёт `unknown`)."""
    got = st.get("why")
    return cast(RekeyWhy, got) if isinstance(got, str) and got in get_args(RekeyWhy) else None


def why_of(applied: Applied | None) -> RekeyWhy:
    """Почему конфиг не встал — кодом провода: не записан — `conf`, служба хоста отказала (в том числе до прогона
    скрипта, `link_not_run`) — `host`, иначе — линк не поднялся, `link_down`."""
    if applied is None or applied.why == "link_not_run":
        return "host"
    if applied.why == "link_write":
        return "conf"
    return "link_down"


def decline(ctx: Ctx, st: Rec, why: RekeyWhy) -> None:
    """Метка отказа без конфигов: повтор того же номера получит тот же отказ без работы (до срока метки)."""
    with ctx.store.tx():
        ctx.store.put({"id": st.get("id"), "phase": "declined", "at": ctx.now(),
                       "fp": st.get("fp") or "", "auto": st.get("auto") or "", "why": why})
        ctx.store.put_text(NEXT, "")
        ctx.store.put_text(PREV, "")


def reconnect(ctx: Ctx) -> None:
    """Сессию на прежних ключах — прочь, новая попытка — сразу (см. шапку)."""
    try:
        ctx.channel.reconnect()
    except Exception as e:                                # noqa: BLE001 — ответ сервер даст и в сессии после паузы
        log.warning("смена ключей линка: переподключение канала не запрошено: %s", e)


def handshake(ctx: Ctx) -> bool | None:
    """Линк жив по живому рукопожатию (см. шапку): `True` — рукопожатие не старше порога `gw.host`, `False` — его не
    было, оно старше, интерфейса линка нет или пир не один, `None` — не узнать."""
    try:
        peer = ctx.host.link_peer()
    except (HostRefused, ApiError) as e:
        log.info("смена ключей линка: пир линка не прочитан: %s", e)
        return None
    if peer is None:
        log.info("смена ключей линка: интерфейса линка в ядре нет — линк мёртв")
        return False
    return bool(peer.alive)


def transient(e: HostRefused | ApiError) -> bool:
    """Отказ службы хоста временный — повтор имеет смысл (то же правило, что `kernel.host.later`): у исключения
    стороны хоста — по самому отказу, у отказа общей формы (`unavailable{via: core, code, why}`) — по его данным."""
    if isinstance(e, HostRefused):
        return later(e.refusal)
    if e.name == "busy":
        return True
    code, why = e.data.get("code"), e.data.get("why")
    if e.name != "unavailable" or e.data.get("via") != "core" or code not in get_args(HostCode):
        return False
    return later(HostRefusal(op=str(e.data.get("op") or ""), code=cast(HostCode, code),
                             why=str(why) if isinstance(why, str) else ""))


def live_priv(ctx: Ctx) -> str | None:
    """Закрытый ключ установленного конфига линка; не узнать (служба хоста не ответила, конфига нет) — `None`."""
    try:
        conf = ctx.host.link_conf()
    except (HostRefused, ApiError) as e:
        log.info("смена ключей линка: конфиг линка не прочитан: %s", e)
        return None
    if conf is None:
        return None
    return priv_of(conf.conf) or None


def live_is_next(ctx: Ctx) -> bool | None:
    """Живой конфиг линка — новый? По закрытому ключу: запись состояния после сбоя посреди применения может врать.
    `None` — не знать."""
    live, nxt = live_priv(ctx), priv_of(ctx.store.text(NEXT))
    if live is None or not nxt:
        return None
    return live == nxt


def session_is_next(ctx: Ctx) -> bool | None:
    """Живая сессия канала открыта новым ключом линка (`True`) или прежним (`False`); не узнать или ключ третий —
    `None`."""
    try:
        seen = ctx.channel.session_print()
    except (HostRefused, ApiError):
        return None
    if not seen:
        return None
    for name, on_new in ((NEXT, True), (PREV, False)):
        priv = priv_of(ctx.store.text(name))
        if priv and key_print(channel_key(priv)) == seen:
            return on_new
    return None


def displaced(ctx: Ctx) -> bool:
    """Живой конфиг линка — ни прежний, ни новый: линк поставил кто-то другой (новое подключение командой поставило
    линк на ключах токена). Такой переход больше не о стоящем линке — поиск перекладывал бы свои конфиги поверх
    чужого. Не узнать — не вытеснен."""
    live = live_priv(ctx)
    prev, nxt = priv_of(ctx.store.text(PREV)), priv_of(ctx.store.text(NEXT))
    if live is None or not prev or not nxt:
        return False
    return live not in (prev, nxt)


__all__ = ["Put", "decline", "displaced", "handshake", "live_is_next", "live_priv", "put", "reconnect", "reply",
           "session_is_next",
           "transient", "why_of"]
