"""uplink.py — раздел `uplink` документа: сравнение со стоящим, ключи признания, постановка, наблюдение «аплинк
мёртв» и повтор тактом.

Источник желаемого — сервер: присланный аплинк ставится по приходу документа, одна попытка на документ. Совпал со
стоящим — ничего; отличаются только ключи признания — `uplink_keys_put`; иначе — транзакция `gw.host.uplink_put`.
Не встал — серверу окончательный отказ раздела (не `retry`: сервер гонял бы постановку каждый период, и каждая
попытка на минуту роняла бы рабочий аплинк), присланное шлюз хранит (`held.py`). Ставит его снова только такт — и
только когда стоящий аплинк сам `UPLINK_DEAD_S` подряд без свежего рукопожатия и с прошлой шедшей транзакции прошло
`EMERGENCY_GAP_S`: терять тогда нечего, а иначе шлюз остался бы без дороги навсегда (сервер до него не дотянется).
Живой аплинк трогает только новый документ (другой отпечаток): повтор того же документа, чья транзакция шла (сервер
шлёт документ целиком при расхождении любого раздела), получает тот же окончательный отказ без транзакции — правило
держит шлюз, а не поведение сервера. «Занято» (обвязка, служба хоста не ответила, журнал отката не довёлся) —
транзакция не шла: `retry`, сервер пришлёт тот же документ, и попытка пойдёт. Отказ агента до любых касаний хоста
(`UPLINK_UNTOUCHED`: аплинк не найден, чужой туннель на его месте) — окончательный, но не «транзакция шла»: повтор
того же документа пробует снова (человек мог назвать аплинк настройкой или убрать туннель). Прерванную перезапуском
или отложенную транзакцию откатывает `uplink_recover` — до сравнения (иначе полуновое на диске сравнилось бы как
«то же») и тактом.
"""
from __future__ import annotations

import logging
import re
from typing import Final, Literal, Mapping

from awgbot.agent.gw.cfg import held, reply, standing
from awgbot.agent.gw.cfg.ctx import Ctx
from awgbot.agent.gw.cfg.model import EMERGENCY_GAP_S, UPLINK_DEAD_S, DocNote
from awgbot.agent.gw.cfg.reply import Outcome
from awgbot.agent.gw.host.model import UPLINK_UNTOUCHED, Recovered, UplinkPut
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.wire.gwchan import prints
from awgbot.agent.wire.gwchan.doc import UplinkConf
from awgbot.agent.wire.gwchan.reasons import Reason
from awgbot.proto import events as ev
from awgbot.proto.errors import ApiError
from awgbot.proto.types import OS_TEXT_MAX, sys_text

log = logging.getLogger("awgbot.agent.gw.cfg")

UplinkVerdict = Literal["same", "keys", "put"]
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


def verdict(have: UplinkConf | None, want: UplinkConf) -> UplinkVerdict:
    """Что делать с разделом: ничего (то же), только ключи признания (стоящий ими по-прежнему признаётся) или
    поставить."""
    if have is not None and prints.uplink_print(have) == prints.uplink_print(want):
        return "same"
    canon = standing.canon_uplink(want.conf)
    if have is not None and canon and standing.canon_uplink(have.conf) == canon:
        mine = standing.device_pub(have.conf)
        if mine and mine in (want.pubkey, want.prev_pubkey):
            return "keys"
    return "put"


def recover_note(ctx: Ctx, out: Outcome) -> Recovered | None:
    got = _recover(ctx)
    if got is not None:
        out.note("uplink_recovered" if got.ok else "uplink_recover_failed", got.back_detail)
    return got


def rolled(ctx: Ctx) -> None:
    """Первый шаг такта: прерванная или отложенная транзакция аплинка — назад, исход событием."""
    try:
        ctx.host.link_recover()                           # и постановку линка без исхода: по нему идёт канал
    except (HostRefused, ApiError) as e:
        log.warning("шлюз: возврат прежнего конфига линка не прошёл: %s", e)
    got = _recover(ctx)
    if got is None:
        return
    variant = "interrupted" if got.interrupted else "deferred"
    ctx.events.emit(ev.evt_gateway_uplink_rolled_back if got.ok else ev.evt_gateway_uplink_rollback_failed, variant)


def pending(ctx: Ctx) -> bool:
    """Журнал отката аплинка стоит (`gw.host.uplink_pending()`); не узнать — «стоит»: сравнивать стоящее нельзя."""
    try:
        return ctx.host.uplink_pending()
    except (HostRefused, ApiError) as e:
        log.debug("шлюз: журнал транзакции аплинка не прочитан: %s", e)
        return True


def section(ctx: Ctx, out: Outcome, want: UplinkConf | None) -> None:
    """Раздел аплинка документа. Раздела у сервера нет — присланное прежде больше не желаемое: запись прочь."""
    if want is None:
        held.drop(ctx)
        return
    tried = _tried(ctx, out)
    if recover_note(ctx, out) is None and pending(ctx):
        # откат не довёлся (замки службы хоста заняты): на диске может быть ещё новый конфиг, и сравнение сказало бы
        # «то же» о том, что откат вот-вот уберёт; ничего не тронуто — сервер повторит (а транзакция этого документа
        # уже шла — тот же окончательный отказ: `retry` гонял бы документ каждый такт доставки, пока откат не доведён)
        if tried is not None:
            _again(out, tried)
            return
        held.put(ctx, want, out.gen, out.digest)
        out.failed["uplink"] = reply.reason("busy", k="applying")
        out.retry = True
        return
    try:
        have = standing.uplink(ctx)
    except (HostRefused, ApiError) as e:
        out.failed["uplink"] = reply.refused(e)
        out.retry = True                                  # стоящее не прочиталось: ничего не тронуто, сервер повторит
        return
    how = verdict(have, want)
    if how == "same":
        held.drop(ctx)
        out.ok("uplink")
    elif how == "keys":
        _keys(ctx, out, want)
    elif tried is not None:
        _again(out, tried)
    else:
        _put(ctx, out, have, want)


def _tried(ctx: Ctx, out: Outcome) -> held.Tried | None:
    """Транзакция этого документа (по отпечатку) уже шла и не встала — отметка записи; нет — `None`."""
    h = held.get(ctx)
    return h.tried if h is not None and h.tried is not None and h.tried.digest == str(out.digest) else None


def _again(out: Outcome, tried: held.Tried) -> None:
    """Повтор документа, чья транзакция шла: тот же окончательный отказ (и `unreverted` — сервер судит раздел по
    новому ответу и иначе стёр бы «прежний не вернулся»), без транзакции, пояснения и записи."""
    log.info("шлюз: документ №%s уже ставил аплинк — повтор без транзакции", out.gen)
    out.failed["uplink"] = tried.why
    if tried.unreverted:
        out.unreverted.append("uplink")


def _keys(ctx: Ctx, out: Outcome, want: UplinkConf) -> None:
    """Только ключи признания. Не встали — присланное в запись (раздел не стоит; такт при мёртвом аплинке поставит
    его транзакцией: конфиг тот же, ключи лягут)."""
    try:
        put = ctx.host.uplink_keys_put(want)
    except ApiError as e:
        held.put(ctx, want, out.gen, out.digest)
        if e.name == "busy":                              # обвязка занята — ничего не тронуто, сервер повторит
            out.failed["uplink"] = reply.reason("busy")
            out.retry = True
            return
        out.failed["uplink"] = reply.refused(e)
        return
    except HostRefused as e:
        held.put(ctx, want, out.gen, out.digest)
        out.failed["uplink"] = reply.refused(e)
        return
    if put.state == "applied":
        held.drop(ctx)
        out.ok("uplink", changed=True)
    else:
        held.put(ctx, want, out.gen, out.digest)
        out.failed["uplink"] = reply.reason("unit", k=put.why, d=put.detail)


def _fresh(ctx: Ctx, have: UplinkConf | None) -> bool:
    """Первый аплинк шлюза, подключённого командой: интерфейса аплинка ещё нет — его имя называет присланное."""
    return have is None and ctx.join.fresh_uplink()


def _put(ctx: Ctx, out: Outcome, have: UplinkConf | None, want: UplinkConf) -> None:
    """Транзакция аплинка. Вызов отказал (обвязка занята, служба хоста не ответила) — транзакция не шла: `retry`.
    Шла — пауза такта отсчитывается от неё; не встал — окончательный отказ с причиной, пояснение итога, присланное —
    в запись с отметкой «транзакция документа шла»; прежний не вернулся — ещё `unreverted`. Отказ агента до касаний
    хоста (`UPLINK_UNTOUCHED`) — окончательный отказ и запись, но без отметки и без паузы такта."""
    fresh = _fresh(ctx, have)
    try:
        put = ctx.host.uplink_put(want, fresh=fresh)
    except (ApiError, HostRefused) as e:
        log.info("шлюз: конфиг аплинка с сервера не поставлен — сервер повторит: %s", e)
        held.put(ctx, want, out.gen, out.digest)
        out.failed["uplink"] = reply.reason("busy") if isinstance(e, ApiError) and e.name == "busy" else reply.refused(e)
        out.retry = True
        return
    untouched = put.state == "refused" and put.why in UPLINK_UNTOUCHED
    if not untouched:
        ctx.memory.put_at = ctx.monotonic()
    if put.state == "applied":
        held.drop(ctx)
        out.ok("uplink", changed=True)
        if fresh:
            _first_uplink(ctx)
        return
    why, back = reply.uplink_why(put), put.state == "revert_failed"
    tried = None if untouched else held.Tried(digest=str(out.digest), why=why, unreverted=back)
    held.put(ctx, want, out.gen, out.digest, tried)
    out.failed["uplink"] = why
    if back:
        out.unreverted.append("uplink")
    out.note(_NOT_UP[put.state],
             put.detail if put.state in ("refused", "reverted") else put.back_detail or put.detail,
             why=_why(put))


_NOT_UP: Final[Mapping[str, DocNote]] = {"refused": "uplink_refused", "reverted": "uplink_reverted",
                                         "revert_failed": "uplink_revert_failed",
                                         "revert_pending": "uplink_revert_pending"}


def _why(put: UplinkPut) -> Reason | None:
    """Код причины обвязки для пояснения (у невернувшегося — почему не вернулся прежний); не назван — `None`."""
    code = _code(put.why) if put.state == "refused" else \
        (_code(put.back_why) or _code(put.why)) if put.state == "revert_failed" else ""
    return Reason(c=code) if code else None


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
    """Постановка тактом не удалась: скрипт не принял, не поднялся (прежний на месте) или прежний не вернулся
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
    """Такт после отката (`rolled`): присланный и не вставший аплинк есть, а стоящий мёртв по своему наблюдению и с
    прошлой шедшей транзакции прошло `EMERGENCY_GAP_S` — поставить его (`wait=0`: такт замка обвязки не ждёт; вызов
    отказал — молча, следующим тактом; стоящее не прочитано — тоже: «не узнать» не «аплинка нет»). Стоящий уже он —
    запись прочь, серверу «применено». Встал — событие, запись прочь и «применено» документу, приславшему его
    последним, — до полного прогона обвязки первому аплинку (минуты); не встал — событие один раз на присланное
    значение, дальше строкой журнала. Ответ за свою постановку, отданный применяемому документу, — следующим тактом
    при живом аплинке (`_owed`)."""
    dead = observe(ctx)
    h = held.get(ctx)
    if h is not None and not dead and ctx.memory.owed == h.server:
        _owed(ctx, h)
        return
    if not dead or h is None:
        return
    last = ctx.memory.put_at
    if last is not None and ctx.monotonic() - last < EMERGENCY_GAP_S:
        return
    try:
        have = standing.uplink(ctx)
    except (HostRefused, ApiError) as e:
        log.info("шлюз: стоящий аплинк не прочитан — постановка тактом ждёт следующего такта: %s", e)
        return
    if have is not None and not pending(ctx) and prints.uplink_print(have) == h.server:
        _settle(ctx, h)
        return
    fresh = _fresh(ctx, have)
    try:
        put = ctx.host.uplink_put(h.up, fresh=fresh, wait=0)
    except (HostRefused, ApiError) as e:
        log.info("шлюз: постановка аплинка тактом — не сейчас: %s", e)
        return
    ctx.memory.put_at = ctx.monotonic()
    if put.state != "applied":
        if h.told:
            log.info("шлюз: присланный аплинк тактом не встал снова: %s %s", put.state, put.why)
        else:
            held.told(ctx, h.server)
            _say_failed(ctx, put)
        return
    _settle(ctx, h, said={"same_device": same_device(have, h.up)})
    if fresh:
        _first_uplink(ctx)


def _owed(ctx: Ctx, h: held.Held) -> None:
    """Ответ, который такт после своей постановки отдал документу (`_settle`, замок занят), а документ его не дал:
    запись всё ещё о поставленном значении и оно стоит — «применено» из записи; не прочитано или стоит журнал
    отката — следующий такт; стоит другое — долга нет (ответ за документом)."""
    try:
        have = standing.uplink(ctx)
    except (HostRefused, ApiError) as e:
        log.info("шлюз: стоящий аплинк не прочитан — ответ за постановку тактом ждёт следующего такта: %s", e)
        return
    if have is None or prints.uplink_print(have) != h.server:
        ctx.memory.owed = None
        return
    if not pending(ctx):                                  # журнал отката стоит — стоящее вот-вот сменится: ждать
        _settle(ctx, h)


def _settle(ctx: Ctx, h: held.Held, said: dict[str, object] | None = None) -> None:
    """Стоящий аплинк — записанное значение `h`: под замком порядка ответов без ожидания — запись прочь, если она
    всё ещё о нём (пока ставили, мог прийти документ с другим аплинком — его запись не трогается), и «применено»
    документу из перечитанной записи; `said` — поставлено тактом (событие — в любом случае). Замок занят —
    применяется документ: запись и ответ — его (дойдёт до раздела, увидит «то же» и ответит сам); раздел аплинка он
    мог уже пройти отказом — тогда ответ за следующим тактом (`memory.owed`: он же ответит, если запись всё ещё о
    поставленном и оно стоит)."""
    if not ctx.memory.answering.acquire(blocking=False):
        if said is not None:
            ctx.events.emit(ev.evt_gateway_uplink_emergency_applied, "", said)
            ctx.memory.owed = h.server
        log.info("шлюз: аплинк стоит по записи, а документ применяется — ответ даст документ или следующий такт")
        return
    ctx.memory.owed = None
    try:
        with ctx.store.tx():
            now = held.get(ctx)
            if now is not None and now.server == h.server:
                held.drop(ctx)
            else:
                now = None
            if said is not None:
                ctx.events.emit(ev.evt_gateway_uplink_emergency_applied, "", said)
        if now is None:
            log.info("шлюз: аплинк стоит по записи, а она уже о другом значении или снята — ответ даст документ")
            return
        reply.one(ctx, now.gen, now.digest, "uplink")
    finally:
        ctx.memory.answering.release()


__all__ = ["UplinkVerdict", "observe", "pending", "recover_note", "rolled", "same_device", "section", "tick",
           "verdict"]
