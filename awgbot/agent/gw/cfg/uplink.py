"""uplink.py — раздел `uplink` документа: сравнение со стоящим, ключи признания, наблюдение «аплинк мёртв»,
аварийное правило на такте.

Аплинк — единственная дорога агента в Telegram, поэтому новый конфиг ставится только с согласия человека
(вопрос с отпечатком ключей). Молча — только ключи признания, если стоящий аплинк ими по-прежнему признаётся;
первый аплинк шлюза, подключённого командой (вопрос задать негде: чата ещё нет); и аварийно — если агент сам
`UPLINK_DEAD_S` подряд видит аплинк без свежего рукопожатия, а приехавший конфиг сервер назвал конфигом этого
шлюза: подтвердить в чате тогда нечем. Аварийное правило проверяется и при приходе документа, и на каждом такте,
пока вопрос висит: событие, уронившее аплинк (финал переезда), обычно и рождает документ — секунды спустя, когда
«10 минут» ещё не набежали. Транзакция — у `gw.host` (`uplink_put`); прерванную перезапуском или отложенную
транзакцию откатывает `uplink_recover` — до сравнения (иначе полуновое на диске сравнилось бы как «то же») и
тактом.
"""
from __future__ import annotations

import logging
import re
from typing import Final, Literal, Mapping

from awgbot.agent.gw.cfg import decide, reply, standing
from awgbot.agent.gw.cfg.ctx import Ctx
from awgbot.agent.gw.cfg.model import EMERGENCY_GAP_S, UPLINK_DEAD_S, DocNote
from awgbot.agent.gw.cfg.reply import Outcome
from awgbot.agent.gw.host.model import Recovered, UplinkPut
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.wire.gwchan import prints
from awgbot.agent.wire.gwchan.doc import Print, UplinkConf
from awgbot.agent.wire.gwchan.reasons import Reason
from awgbot.proto import events as ev
from awgbot.proto.errors import ApiError
from awgbot.proto.types import OS_TEXT_MAX, sys_text

log = logging.getLogger("awgbot.agent.gw.cfg")

UplinkVerdict = Literal["same", "keys", "declined", "fresh", "emergency", "ask"]
_CODE: Final = re.compile(r"[a-z0-9_]{1,64}")


def observe(ctx: Ctx) -> bool:
    """Мёртв ли аплинк — только по своему наблюдению: без свежего рукопожатия (интерфейса нет, пир не отвечал ни
    разу, рукопожатие несвежее) `UPLINK_DEAD_S` подряд по монотонным часам. «Не узнать» окно не начинает и не
    обрывает. Перезапуск агента начинает наблюдение заново. Факт — последний такт монитора (`gw.host.uplink`)."""
    try:
        hs = ctx.host.uplink().handshake
    except (HostRefused, ApiError):
        hs = "unknown"
    mem, now = ctx.memory, ctx.monotonic()
    if hs == "fresh":
        mem.dead_since = None
        return False
    if hs == "unknown":
        return mem.dead_since is not None and now - mem.dead_since >= UPLINK_DEAD_S
    if mem.dead_since is None:
        mem.dead_since = now
    return now - mem.dead_since >= UPLINK_DEAD_S


def same_device(have: UplinkConf | None, want: UplinkConf) -> bool:
    """Ключ устройства в новом конфиге — тот же, что у стоящего аплинка."""
    mine = standing.device_pub(have.conf) if have is not None else ""
    return bool(mine) and mine == standing.device_pub(want.conf)


def verdict(ctx: Ctx, have: UplinkConf | None, want: UplinkConf) -> tuple[UplinkVerdict, Print]:
    """Что делать с разделом и отпечаток серверного значения. Ключ устройства в конфиге проверка документа уже
    сверила с открытым ключом слота: сервер называет его конфигом этого шлюза."""
    server = prints.uplink_print(want)
    if have is not None and prints.uplink_print(have) == server:
        return "same", server
    canon = standing.canon_uplink(want.conf)
    if have is not None and canon and standing.canon_uplink(have.conf) == canon:
        mine = standing.device_pub(have.conf)
        if mine and mine in (want.pubkey, want.prev_pubkey):
            return "keys", server
    if ctx.store.declined().get("uplink") == server:
        return "declined", server
    if have is None and ctx.join.fresh_uplink():
        return "fresh", server
    new = standing.device_pub(want.conf)
    if new and new in (want.pubkey, want.prev_pubkey) and observe(ctx):
        return "emergency", server
    return "ask", server


def recover_note(ctx: Ctx, out: Outcome) -> Recovered | None:
    got = _recover(ctx)
    if got is not None:
        _settled(ctx)
        out.note("uplink_recovered" if got.ok else "uplink_recover_failed", got.back_detail)
    return got


def rolled(ctx: Ctx) -> None:
    """Первый шаг такта — до снятия потерявших смысл вопросов: прерванная или отложенная транзакция аплинка назад
    (исход событием), после неё вопрос — о стоящем теперь; отпечаток, ждущий перечитывания (`decide.BACK`), —
    перечитать."""
    got = _recover(ctx)
    if got is None:
        w = ctx.store.wait().get("uplink")
        if w is not None and w.get(decide.BACK):
            _settled(ctx)
        return
    _settled(ctx)
    variant = "interrupted" if got.interrupted else "deferred"
    ctx.events.emit(ev.evt_gateway_uplink_rolled_back if got.ok else ev.evt_gateway_uplink_rollback_failed, variant)


def _settled(ctx: Ctx) -> None:
    """Откат исполнен: вопрос (если висит) — о том, что стоит теперь; прежний не вернулся — человек решает заново."""
    decide.uplink_after(ctx, _standing_print(ctx))


def after(ctx: Ctx, was: bool, state: str = "", server: Print = "") -> None:
    """Вопрос об аплинке после `uplink_put`, не вставшего (`state` — исход; пусто — отказ исключением). `was` —
    журнал отката стоял до вызова (`decide.uplink_pending`, прочитанный перед ним).

    Прежний не вернулся (`revert_failed`) — вопрос о том, что стоит теперь (иначе ближайшее сравнение сняло бы его
    как правку руками, а сервер, ждущий ответа, документ не повторил бы). Любой другой исход: транзакция сама доводит
    стоявший журнал, и прежний мог не вернуться, а свой исход она говорит о новом конфиге (`reverted`, `refused`,
    занятость) — журнал стоял и его больше нет, значит вопрос о стоящем теперь. Журнала не было — транзакция
    отката не доводила и стоящее не тронула: ни чтений хоста, ни базы. Журнал стоит (откат отложен) — ничего: пока
    он стоит, сравнения нет (`decide.stale`), доведёт такт."""
    if state == "revert_failed":
        decide.uplink_after(ctx, _standing_print(ctx), server)
    elif was and not decide.uplink_pending(ctx):
        _settled(ctx)


def _standing_print(ctx: Ctx) -> Print | None:
    try:
        return standing.mine(ctx, "uplink")
    except (HostRefused, ApiError) as e:
        log.info("шлюз: стоящий аплинк после отката не прочитан: %s", e)
        return None


def section(ctx: Ctx, out: Outcome, want: UplinkConf | None) -> None:
    """Раздел аплинка документа. Раздела у сервера нет — висящий вопрос потерял смысл."""
    if want is None:
        decide.release(ctx, "uplink", "server")
        return
    if recover_note(ctx, out) is None and decide.uplink_pending(ctx):
        _undone(ctx, out, want)
        return
    try:
        have = standing.uplink(ctx)
    except (HostRefused, ApiError) as e:
        out.failed["uplink"] = reply.refused(e)
        out.retry = True                                  # стоящее не прочиталось: ничего не тронуто, сервер повторит
        return
    how, server = verdict(ctx, have, want)
    mine = prints.uplink_print(have) if have is not None else ""
    if how == "same":
        decide.release(ctx, "uplink", "server")
        out.ok("uplink")
    elif how == "keys":
        _keys(ctx, out, want)
    elif how == "declined":
        decide.release(ctx, "uplink", "server")
        out.declined["uplink"] = server
    elif how in ("emergency", "fresh"):
        _put(ctx, out, have, want, how, mine, server)
    else:
        decide.hold(ctx, "uplink", decide.uplink_value(want), mine, server, out.gen, out.digest)
        out.wait["uplink"] = server


def _undone(ctx: Ctx, out: Outcome, want: UplinkConf) -> None:
    """Журнал отката стоит и сейчас (замки службы хоста заняты): на диске может быть ещё новый конфиг, и сравнение
    сказало бы «то же» о том, что откат вот-вот уберёт. Вопрос висит — раздел ждёт: вопрос о присланном значении с
    отпечатком стоящего при вопросе, сравнит такт после отката. Вопроса нет — сравнивать не с чем: обвязка занята,
    сервер повторит. Откат успел исполниться между чтениями — вопрос о стоящем теперь (такт мог перевесить его раньше
    этой записи)."""
    w, _raw = decide.held(ctx, "uplink")
    if w is None:
        out.failed["uplink"] = reply.reason("busy", k="applying")
        out.retry = True
        return
    server = prints.uplink_print(want)
    decide.hold(ctx, "uplink", decide.uplink_value(want), str(w.get("mine") or ""), server, out.gen, out.digest)
    out.wait["uplink"] = server
    if not decide.uplink_pending(ctx):
        _settled(ctx)


def _keys(ctx: Ctx, out: Outcome, want: UplinkConf) -> None:
    try:
        put = ctx.host.uplink_keys_put(want)
    except ApiError as e:
        if e.name == "busy":                              # обвязка занята — ничего не тронуто, сервер повторит
            out.failed["uplink"] = reply.reason("busy")
            out.retry = True
            return
        out.failed["uplink"] = reply.refused(e)
        return
    except HostRefused as e:
        out.failed["uplink"] = reply.refused(e)
        return
    if put.state == "applied":
        decide.release(ctx, "uplink", "server")
        out.ok("uplink", changed=True)
    else:
        out.failed["uplink"] = reply.reason("unit", k=put.why, d=put.detail)


def _put(ctx: Ctx, out: Outcome, have: UplinkConf | None, want: UplinkConf, how: UplinkVerdict, mine: Print,
         server: Print) -> None:
    """Молча (первый аплинк, аварийно). Не встал — ни по какой причине не «отвергнуто»: обвязка занята, пир ещё не
    поднят, DNS, откат отложен — раздел ждёт как вопрос (заданный заново), исход — пояснением итога; аварийную
    попытку повторит такт. Пауза аварийных попыток отсчитывается, только если транзакция шла."""
    same = same_device(have, want)
    # журнал мог встать после проверки раздела — читаем перед самым вызовом. До замка транзакции остаются
    # миллисекунды (имя интерфейса аплинка: строки юнита, состояние, опрос интерфейсов); чужая транзакция, целиком
    # прошедшая в них, не видна, но оставить журнал она может, только отложив свой откат, — это несколько отказов
    # подряд
    was = decide.uplink_pending(ctx)
    try:
        put = ctx.host.uplink_put(want, fresh=how == "fresh")
    except ApiError as e:
        log.info("шлюз: конфиг аплинка с сервера не поставлен — ждёт как вопрос: %s", e)
        _wait(ctx, out, want, mine, server, "uplink_busy" if e.name == "busy" else "uplink_refused")
        after(ctx, was)
        return
    except HostRefused as e:
        log.info("шлюз: конфиг аплинка с сервера не поставлен — ждёт как вопрос: %s", e)
        _wait(ctx, out, want, mine, server, "uplink_refused", e.refusal.detail)
        after(ctx, was)
        return
    if how == "emergency":
        ctx.memory.emergency_at = ctx.monotonic()
    if put.state == "applied":
        decide.release(ctx, "uplink", "server")
        out.ok("uplink", changed=how == "fresh")
        if how == "emergency":
            out.note("uplink_emergency_same" if same else "uplink_emergency")
        else:
            _first_uplink(ctx)
        return
    _wait(ctx, out, want, mine, server, _NOT_UP[put.state],
          put.detail if put.state in ("refused", "reverted") else put.back_detail or put.detail,
          _code(put.why) if put.state == "refused" else
          (_code(put.back_why) or _code(put.why)) if put.state == "revert_failed" else "")
    after(ctx, was, put.state, server)


_NOT_UP: Final[Mapping[str, DocNote]] = {"refused": "uplink_refused", "reverted": "uplink_reverted",
                                         "revert_failed": "uplink_revert_failed",
                                         "revert_pending": "uplink_revert_pending"}


def _wait(ctx: Ctx, out: Outcome, want: UplinkConf, mine: Print, server: Print, code: DocNote,
          detail: str = "", why: str = "") -> None:
    """`why` — код причины обвязки (у невернувшегося — почему не вернулся прежний); пусто — не назван."""
    out.note(code, detail, why=Reason(c=why) if why else None)
    decide.hold(ctx, "uplink", decide.uplink_value(want), mine, server, out.gen, out.digest, force=True)
    out.wait["uplink"] = server


def _first_uplink(ctx: Ctx) -> None:
    """Обвязка ставилась без аплинка и ключей признания — заново полным прогоном, уже с ними."""
    try:
        got = ctx.host.reassert("first_uplink")
    except (HostRefused, ApiError) as e:
        log.warning("шлюз: обвязка после первого аплинка не перевыставлена: %s", e)
        return
    if got.state != "done":
        log.warning("шлюз: обвязка после первого аплинка не перевыставлена: %s %s", got.state, got.why)


def _recover(ctx: Ctx) -> Recovered | None:
    try:
        return ctx.host.uplink_recover()
    except (HostRefused, ApiError) as e:
        log.info("шлюз: откат прерванного применения аплинка отложен: %s", e)
        return None


def _code(raw: str) -> str:
    return raw if _CODE.fullmatch(raw) else ("unknown" if raw else "")


def _say_failed(ctx: Ctx, put: UplinkPut) -> None:
    """Аварийная попытка не удалась: скрипт не принял, не поднялся (прежний на месте) или прежний не вернулся
    (в том числе откат отложен)."""
    fields: dict[str, object] = {}
    if put.state == "reverted":
        ctx.events.emit(ev.evt_gateway_uplink_apply_failed, "reverted")
        return
    for name, val in (("reason", _code(put.why)), ("os", sys_text(put.detail, OS_TEXT_MAX))):
        if val:
            fields[name] = val
    if put.state == "refused":
        ctx.events.emit(ev.evt_gateway_uplink_apply_failed, "refused", fields)
        return
    for name, val in (("back_why", _code(put.back_why)), ("back_os", sys_text(put.back_detail, OS_TEXT_MAX))):
        if val:
            fields[name] = val
    ctx.events.emit(ev.evt_gateway_uplink_apply_failed, "revert_failed", fields)


def tick(ctx: Ctx) -> None:
    """Такт после отката (`rolled`) и снятия потерявших смысл вопросов: вопрос об аплинке висит, а аплинк мёртв по
    своему наблюдению — аварийно (не чаще `EMERGENCY_GAP_S`, не при памятке «оставить своё»), ответ серверу — в
    очередь."""
    dead = observe(ctx)
    wait, raw = decide.held(ctx, "uplink")
    want = decide.uplink_of(raw)
    if not dead or wait is None or want is None:
        return
    last = ctx.memory.emergency_at
    if last is not None and ctx.monotonic() - last < EMERGENCY_GAP_S:
        return
    server = str(wait.get("server") or "")
    if ctx.store.declined().get("uplink") == server:
        return                                            # человек отказался — аварийно не ставим
    try:
        have = standing.uplink(ctx)
    except (HostRefused, ApiError):
        have = None
    same = same_device(have, want)
    was = decide.uplink_pending(ctx)
    try:
        put = ctx.host.uplink_put(want, wait=0)           # такт замка обвязки не ждёт
    except (HostRefused, ApiError) as e:
        log.info("шлюз: аварийная постановка аплинка — не сейчас: %s", e)
        after(ctx, was)
        return
    ctx.memory.emergency_at = ctx.monotonic()
    if put.state != "applied":
        _say_failed(ctx, put)
        after(ctx, was, put.state, server)
        return                                            # вопрос висит, попытка повторится
    with ctx.store.tx():
        # пока ставили, вопрос мог смениться: другой документ с другим аплинком — его вопрос не снимаем и «применено»
        # не шлём (сервер принял бы ответ за итог нового); человек ответил или вопрос сняли — ответ уже дал тот, кто
        # снял, и памятку «оставить своё» тоже ставит он; тот же аплинк в новом документе — ответ ему, его номером
        now, _ = decide.held(ctx, "uplink")
        same_question = now is not None and str(now.get("server") or "") == server
        if same_question:
            decide.release(ctx, "uplink", "server")
            decide.remember(ctx, "uplink", "")
        ctx.events.emit(ev.evt_gateway_uplink_emergency_applied, "", {"same_device": bool(same)})
    if now is None:
        log.info("шлюз: аварийно поставлен аплинк, а вопрос о нём уже снят — ответ серверу дал тот, кто снял")
        return
    if not same_question:
        log.info("шлюз: аварийно поставлен аплинк прежнего документа — вопрос нового остаётся")
        return
    gen, digest = now.get("gen"), now.get("hash")
    reply.one(ctx, gen if isinstance(gen, int) else 0, str(digest or ""), "uplink", applied=True)


__all__ = ["UplinkVerdict", "after", "observe", "recover_note", "rolled", "same_device", "section", "tick",
           "verdict"]
