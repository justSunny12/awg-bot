"""_flow.py — ход смены ключей линка: новые ключи, предложение шлюзу, его ответ, переключение стороны сервера и
фиксация по `hello` новым ключом.

Новые ключи, PSK и обфускацию обеих сторон рождает служба хоста на шаге `link.slot_rekey(stage)`; живые не
трогаются, пока шлюз не согласится. Шлюзовая сторона новых ключей (`link.slot_side(next)`) едет шлюзу словом
`link_next`; в сессии сопряжения — под ключом сопряжения (это делает часть сопряжения). Согласие (`link_ack ready`)
→ `link_go` в сокет → через `COMMIT_DELAY_S` (такт `slots.rekey_commit` по просьбе планировщику) сторона сервера
на новых ключах (`commit`), сессия на прежних ключах закрывается: шлюз приходит `hello` новым ключом, и это и есть фиксация — ДО любого слова сервера в этой сессии
(шлюз закрепляет выбор по первому слову). Не вышло переключиться — прежние ключи назад.
"""
from __future__ import annotations

import logging
import math
import secrets
from dataclasses import dataclass, field
from datetime import datetime
from typing import Mapping, Sequence

from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.slots import _awaited as awaited
from awgbot.agent.slots import _bare, _keylink, _slot
from awgbot.agent.slots import jobs as slot_jobs
from awgbot.agent.slots._ctx import Ctx
from awgbot.agent.slots._ports import Out
from awgbot.agent.slots.model import FLEET, INSTALLING, JOINING, REKEY_ACTIVE, SlotId
from awgbot.agent.slots.rekey import _rec
from awgbot.agent.slots.store import SlotRow
from awgbot.agent.wire import keys
from awgbot.agent.wire.gwchan import doc, prints, reasons, wgconf
from awgbot.agent.wire.gwchan.kinds import Json
from awgbot.core.link.model import Conf, SlotRekeyStep
from awgbot.proto import events as ev
from awgbot.proto.errors import ApiError
from awgbot.proto.types import OS_TEXT_MAX, sys_text

log = logging.getLogger("awgbot.agent.slots")

_JOIN_LIVE = frozenset({"waiting", "connected", "accepted", "closing"})   # слот в сопряжении: ключи ведёт оно


@dataclass
class Mem:
    """Память процесса смены ключей: чей `link_next` уже ушёл нынешней сессии слота (тот же номер второй раз в ту
    же сессию не шлётся: шлюз, спросивший человека, второй раз не спросит), когда I1 сервера не прочитался."""
    sent: dict[int, str] = field(default_factory=dict)
    i1_failed_at: float | None = None
    # I1 шлюзовой стороны по слотам: (отметка, когда прочитан, значение) — такт I1 не читает секрет линка каждые 30 с
    link_i1: dict[int, tuple[tuple[str, ...], float, str]] = field(default_factory=dict)


class NoI1(Exception):
    """Смене ради I1 менять не на что: I1 интерфейса AWG сервера не прочитан."""


def failed(why: str, **data: object) -> ApiError:
    return ApiError("failed", {"why": why, **data})


def busy(why: str, slot: int | None = None) -> ApiError:
    """Временное условие (`fleet`, `joining`, `installing`): повтор через секунды имеет смысл — не `failed`,
    который диспетчер хранит под ключом вызова."""
    if slot is None:
        return ApiError("busy", {"why": why})
    return ApiError("busy", {"why": why, "slot": slot})


def step(ctx: Ctx, row: SlotRow, what: SlotRekeyStep, i1: str | None = None) -> None:
    """Шаг смены ключей службы хоста; не `ok` — `HostRefused`."""
    link = _keylink.slot_link(ctx, row.id, row.link_if, row.link_port, row.link_cidr, peers=True)
    _keylink.ran_ok("link.slot_rekey", ctx.host.slot_rekey(link, what, i1 or None))


def step_quiet(ctx: Ctx, row: SlotRow, what: SlotRekeyStep) -> bool:
    """Шаг уборки (прочь новые, назад прежние): отказ — строка журнала, переход всё равно снимается (как в 4.2.0)."""
    try:
        step(ctx, row, what)
        return True
    except (HostRefused, ApiError) as e:
        log.warning("slots: ключи линка слота %s, шаг %s: %s", row.id, what, e)
        return False


def age(ctx: Ctx, now: datetime, moment: Json, default: float) -> float:
    try:
        return now.timestamp() - ctx.clock.parse(str(moment)).timestamp()
    except (TypeError, ValueError):
        return default


# ── I1 ───────────────────────────────────────────────────────────────────────
def server_i1(ctx: Ctx, mem: Mem, cached: bool = False, backoff_s: float = 0) -> tuple[bool, str]:
    """(прочитано, значение) I1 основного интерфейса AWG сервера (`peers.params`); пусто — строки нет. `cached` —
    после неудачи чтения `backoff_s` секунд без обращения: интерфейс, который не отвечает, такт иначе дёргал бы
    каждые 30 с."""
    now = ctx.monotonic()
    if cached and mem.i1_failed_at is not None and now - mem.i1_failed_at < backoff_s:
        return False, ""
    try:
        ifaces = ctx.peers.ifaces()
        if not ifaces:
            raise LookupError("нет интерфейса")
        params = ctx.peers.params(ifaces[0].name)
    except (HostRefused, ApiError, LookupError) as e:
        if mem.i1_failed_at is None or now - mem.i1_failed_at >= backoff_s:
            log.info("slots: I1 интерфейса AWG сервера не прочитан: %s", e)
        mem.i1_failed_at = now
        return False, ""
    mem.i1_failed_at = None
    return True, next((str(o.value).strip() for o in params.opts if o.key.lower() == "i1"), "")


def link_i1(ctx: Ctx, row: SlotRow) -> tuple[bool, str]:
    """(прочитано, значение) I1 выданной шлюзовой стороны линка; не прочитана — «не узнать», а не «I1 нет»."""
    try:
        return True, _keylink.value(_keylink.side(ctx, row.link_if), "Interface", "I1")
    except HostRefused:
        return False, ""


def i1_for(ctx: Ctx, mem: Mem, row: SlotRow, auto: str) -> str:
    """I1 шлюзовой стороне: интерфейса AWG сервера; не прочитан — ручная смена оставляет стоящий у линка (не
    снимать I1 случайно), смена ради I1 — `NoI1` (менять не на что)."""
    ok, want = server_i1(ctx, mem)
    if ok:
        return want
    if auto == "i1":
        raise NoI1()
    return link_i1(ctx, row)[1]


# ── начало ───────────────────────────────────────────────────────────────────
def next_conf(ctx: Ctx, row: SlotRow) -> tuple[str, str]:
    """(текст шлюзовой стороны новых ключей со штампом контракта, отпечаток пары). Не прочитана — `HostRefused`."""
    conf = _keylink.side(ctx, row.link_if, "next")
    text = wgconf.from_lines(Conf(kind=conf.kind, lines=conf.lines, stamp=doc.LINK_CONTRACT))
    try:
        gw_pub = keys.pubkey_of(keys.read_privkey(conf))
    except ValueError:
        gw_pub = ""
    return text, prints.key_fp(gw_pub, _keylink.value(conf, "Peer", "PublicKey"))


def stage(ctx: Ctx, mem: Mem, slot: int, auto: str = "") -> dict[str, Json]:
    """Новые ключи рядом с живыми; отказы — по договору `rekey` (`auto` — смена без вопроса: `i1` | `join`)."""
    with ctx.live.lock:
        row = _slot.row_of(ctx, slot)
        _bare.refuse_line(ctx, slot)
        if _rec.active(ctx, slot):
            raise failed(REKEY_ACTIVE, slot=int(slot))
        if auto != "join":
            if ctx.releases.get().running():
                raise busy(FLEET)
            head = ctx.store.state.join_head(int(slot))
            if head is not None and head.state in _JOIN_LIVE:
                raise busy(JOINING, slot=int(slot))
            for other in ctx.store.rows.all():
                # сопряжение — новый линк, трафика ещё не несёт: чужая смена ему не помеха
                if other.id != row.id and _rec.active(ctx, other.id):
                    raise failed(REKEY_ACTIVE, slot=int(other.id))
        if not auto and ctx.host.installing():
            raise busy(INSTALLING)
        i1 = i1_for(ctx, mem, row, auto)
        step(ctx, row, "stage", i1)
        try:
            _text, fp = next_conf(ctx, row)
        except HostRefused:
            step_quiet(ctx, row, "drop")
            raise
        rec: dict[str, Json] = {"id": secrets.token_hex(6), "state": "staged", "fp": fp,
                                "at": str(ctx.clock.moment()), "auto": auto if auto in ("i1", "join") else "",
                                "i1": i1}
        with ctx.store.tx():
            _rec.put(ctx, slot, rec)
            ctx.store.state.drop("gwlink_rekey_cancel", int(slot))      # прежний отзыв — не о ней
        mem.sent.pop(int(slot), None)
    log.info("slots: ключи линка слота %s — новые готовы (%s)", slot, fp)
    return rec


def next_body(ctx: Ctx, slot: int) -> dict[str, Json] | None:
    """Тело `link_next` (`conf` — открытым текстом; сопряжение запечатывает его само): смена ждёт шлюза
    (`staged`, `asked`); иначе или шлюзовая сторона не прочиталась — `None`."""
    rec = _rec.get(ctx, slot)
    row = ctx.store.rows.get(int(slot))
    if row is None or rec.get("state") not in ("staged", "asked"):
        return None
    try:
        text, fp = next_conf(ctx, row)
    except HostRefused as e:
        log.warning("slots: ключи линка слота %s — новые не прочитаны: %s", slot, e)
        return None
    body: dict[str, Json] = {"id": str(rec.get("id") or ""), "fp": fp, "conf": text}
    if rec.get("auto"):
        body["auto"] = str(rec["auto"])
    return body


def offers(ctx: Ctx, mem: Mem, slot: int) -> list[Out]:
    """`link_next` обычной сессии: смена ждёт шлюза и этой сессии ещё не уходила (смену после кода сопряжения
    везёт часть сопряжения)."""
    rec = _rec.get(ctx, slot)
    if rec.get("auto") == "join":
        return []
    if rec.get("id") and mem.sent.get(int(slot)) == str(rec["id"]):
        return []                                         # этой смене уже ушло: секрет у службы хоста не читаем
    body = next_body(ctx, slot)
    if body is None or mem.sent.get(int(slot)) == body["id"]:
        return []
    mem.sent[int(slot)] = str(body["id"])
    return [("link_next", body)]


def deliver(ctx: Ctx, mem: Mem, slot: int) -> bool:
    """Отзыв, ждущий сессии, и `link_next` — живой обычной сессии сейчас. Ответ — предложение ушло."""
    rid = _rec.cancel_peek(ctx, slot)
    if rid and ctx.parts.channel.send(SlotId(int(slot)), "link_cancel", {"id": rid}):
        _rec.cancel_done(ctx, slot, rid)
    sent = False
    for kind, body in offers(ctx, mem, slot):
        sent = ctx.parts.channel.send(SlotId(int(slot)), kind, body)
        if not sent:
            mem.sent.pop(int(slot), None)                 # не ушло — уйдёт следующей доставкой
        else:
            log.info("slots: слоту %s ушли новые ключи линка (%s)", slot, body.get("fp"))
    return sent


# ── ответ шлюза и переключение ───────────────────────────────────────────────
def ack(ctx: Ctx, mem: Mem, slot: int, body: Mapping[str, Json]) -> None:
    """`link_ack`: `asked` — шлюз спросил человека; `ready` — `link_go` и переключение; `declined` — снято (а если
    сторона сервера уже переключалась — прежние ключи сразу, не по сроку)."""
    go_id = ""
    with ctx.live.lock:
        rec = _rec.get(ctx, slot)
        if not rec or rec.get("id") != str(body.get("id") or ""):
            return
        state, cur = str(body.get("state") or ""), str(rec.get("state") or "")
        if state == "asked" and cur == "staged":
            _asked(ctx, slot, rec)
            return
        if state == "ready" and cur in ("staged", "asked"):
            go_id = str(rec["id"])
        elif state == "declined" and cur in _rec.BUSY:
            _declined(ctx, slot, rec, body.get("why"))
            return
        else:
            return
    if not ctx.parts.channel.send(SlotId(int(slot)), "link_go", {"id": go_id}):
        # не ушло — ничего не меняется: новая сессия повторит `link_next` с тем же номером, шлюз ответит `ready`
        log.warning("slots: link_go слоту %s не ушёл — переход ждёт новой сессии", slot)
        mem.sent.pop(int(slot), None)
        return
    if go(ctx, slot, go_id):
        # переключение — тактом через `COMMIT_DELAY_S` (просьба планировщику, а не свой поток по часам): прежний
        # отложенный запуск заменяется, такт переключает все смены, где `link_go` уже ушёл
        _slot.later("переключение ключей", lambda: ctx.timer.after(slot_jobs.REKEY_COMMIT, _rec.COMMIT_DELAY_S))


def _asked(ctx: Ctx, slot: int, rec: dict[str, Json]) -> None:
    """Шлюз спросил человека: запись и — шлюзу без бота — событие с отпечатком ключей, одной записью."""
    rec["state"] = "asked"
    with ctx.store.tx():
        _rec.put(ctx, slot, rec)
        if not rec.get("auto") and awaited.no_bot(ctx.store.state.snap(int(slot))):
            fields: dict[str, object] = {"slot": _slot.ref_of(ctx, slot)}
            if rec.get("fp"):
                fields["fp"] = str(rec["fp"])
            ctx.events.emit(ev.evt_gateway_answer_awaited, "link", fields)


def _declined(ctx: Ctx, slot: int, rec: dict[str, Json], why_raw: Json) -> None:
    row = ctx.store.rows.get(int(slot))
    why = reasons.parse_reason("rekey", why_raw) if why_raw is not None else None
    switched, committed = rec.get("state") == "switched", bool(rec.get("committed"))
    if row is not None:
        step_quiet(ctx, row, "revert" if switched and committed else "drop")
    out: dict[str, Json] = {"state": "declined", "at": str(ctx.clock.moment()), "auto": str(rec.get("auto") or "")}
    if why is not None:
        out["why"] = why.c
    with ctx.store.tx():
        _rec.put(ctx, slot, out)
        extra = {"reason": why.c, "os": sys_text(why.d or "", OS_TEXT_MAX)} if why is not None else {}
        if switched:
            # шлюз не поднял линк на новых ключах после `link_go`
            _rec.emit(ctx, ev.evt_gateway_rekey_failed, "not_raised", rec, slot, extra=extra)
        elif why is not None and why.c != "declined":
            _rec.emit(ctx, ev.evt_gateway_rekey_failed, "refused", rec, slot, extra=extra)
        else:
            _rec.emit(ctx, ev.evt_gateway_rekey_declined, "", rec, slot)      # решение человека на шлюзе
    if switched and committed and row is not None:
        _rec.restarted(ctx, slot, row.link_if)


def go(ctx: Ctx, slot: int, rid: str) -> bool:
    """`link_go` ушёл в сокет: дальше — переключение стороны сервера и срок `SWITCH_S`."""
    with ctx.live.lock:
        rec = _rec.get(ctx, slot)
        if rec.get("id") != rid or rec.get("state") not in ("staged", "asked"):
            return False
        rec.update(state="switched", go_at=str(ctx.clock.moment()), committed=False)
        _rec.put(ctx, slot, rec)
        return True


def commit_due(ctx: Ctx) -> None:
    """Такт `slots.rekey_commit`: сторона сервера — на новые ключи у каждой смены, где `link_go` ушёл, а
    переключения ещё не было (такт просят через `COMMIT_DELAY_S` после последнего `link_go` — все прежние успели
    уйти по линку). Ход приходит и раньше срока — ждущий повод (повтор после сбоя) будит такт независимо от
    просьбы: смена переключается не раньше `COMMIT_DELAY_S` от своего `link_go`, остальным — следующий ход в
    оставшийся срок. Сбой одной смены — строка журнала, прочие идут."""
    now, wait = ctx.clock.now(), 0.0
    for row in ctx.store.rows.all():
        rec = _rec.get(ctx, row.id)
        if rec.get("state") != "switched" or rec.get("committed"):
            continue
        # часы, ушедшие назад (или момент не прочесть), переключение не держат: срок — от `link_go`, а не от часов
        left = _rec.COMMIT_DELAY_S - age(ctx, now, rec.get("go_at"), _rec.COMMIT_DELAY_S)
        if 0 < left <= _rec.COMMIT_DELAY_S:
            wait = min(wait, left) if wait else left
            continue
        try:
            try:
                old: bytes | None = _keylink.channel_key(ctx, row.link_if)
            except HostRefused:
                old = None                                # ключ прежней стороны не прочесть — закрыть все сессии
            if commit(ctx, row.id, str(rec.get("id") or "")):
                # сессия на прежних ключах своё отслужила (TCP по линку переживает переподъём интерфейса, а фиксация
                # ждёт `hello` новым ключом) — закрыть её, обычную или сопряжения; пришедшую новым ключом не трогать
                ctx.parts.channel.drop(SlotId(row.id), old)
        except Exception as e:                            # noqa: BLE001 — переключение одной смены не держит прочие
            log.warning("slots: переключение ключей слота %s: %s", row.id, e)
    if wait:
        _slot.later("переключение ключей", lambda: ctx.timer.after(slot_jobs.REKEY_COMMIT, math.ceil(wait)))


def commit(ctx: Ctx, slot: int, rid: str) -> bool:
    """Сторона сервера на новые ключи; не вышло — прежние назад, переход снят. Ответ — переключилась."""
    with ctx.live.lock:
        rec = _rec.get(ctx, slot)
        row = ctx.store.rows.get(int(slot))
        if rec.get("id") != rid or rec.get("state") != "switched" or rec.get("committed") or row is None:
            return False
        try:
            step(ctx, row, "commit")
        except (HostRefused, ApiError) as e:
            log.warning("slots: ключи линка слота %s не переключены: %s", slot, e)
            step_quiet(ctx, row, "revert")
            got = _keylink.refusal_of(e)
            with ctx.store.tx():
                _rec.put(ctx, slot, None)
                _rec.cancel_queue(ctx, slot, rid)
                _rec.emit(ctx, ev.evt_gateway_rekey_failed, "commit_failed", rec, slot,
                          extra={"reason": got[2], "os": sys_text(got[3] or "", OS_TEXT_MAX)} if got else {})
            _rec.restarted(ctx, slot, row.link_if)
            return False
        rec["committed"] = True
        _rec.put(ctx, slot, rec)
    _rec.restarted(ctx, slot, row.link_if)
    return True


def fix(ctx: Ctx, slot: int) -> bool:
    """Первый шаг обычной сессии, до любого слова сервера: в переключении это `hello` новым ключом — переход
    фиксируется здесь. `False` — сессию закрыть молча (сторона сервера ещё не переключилась, приветствие прежним
    ключом или переход занят): шлюз придёт снова. Переход после кода сопряжения — итогом сопряжения."""
    if _rec.get(ctx, slot).get("state") != "switched":
        return True
    if not ctx.live.lock.acquire(timeout=_rec.LOCK_WAIT_S):
        return False
    try:
        rec = _rec.get(ctx, slot)
        row = ctx.store.rows.get(int(slot))
        if rec.get("state") != "switched" or row is None:
            return True
        if not rec.get("committed"):
            return False
        try:
            current: bytes | None = _keylink.channel_key(ctx, row.link_if)
        except HostRefused:
            current = None
        if current is None or current != ctx.parts.channel.session_key(SlotId(int(slot))):
            return False                                  # ключ сессии прочитан до подмены конфига — прежний
        step_quiet(ctx, row, "drop")
        _rec.put(ctx, slot, None)
    finally:
        ctx.live.lock.release()
    log.info("slots: ключи линка слота %s — на новых ключах", slot)
    if rec.get("auto") == "join":
        ctx.parts.join.linked(SlotId(int(slot)))          # сопряжение: карантин снят, отложенное прочь
    else:
        with ctx.store.tx():
            _rec.emit(ctx, ev.evt_gateway_rekey_done, "", rec, slot, done=True)
    return True


def opened(ctx: Ctx, mem: Mem, slot: int) -> Sequence[Out]:
    """Сессия открыта: фиксация; затем отзыв, ждущий сессии, и `link_next` (уходят после слов прочих частей)."""
    mem.sent.pop(int(slot), None)
    if not fix(ctx, slot):
        log.info("slots: слот %s пришёл посреди переключения ключей — закрываю, придёт снова", slot)
        ctx.parts.channel.drop(SlotId(int(slot)))
        return []
    out: list[Out] = []
    rid = _rec.cancel_peek(ctx, slot)
    if rid:
        out.append(("link_cancel", {"id": rid}))           # из очереди снимет доставка, когда уход подтвердится
    return out + offers(ctx, mem, slot)


__all__ = ["Mem", "NoI1", "ack", "busy", "commit", "commit_due", "deliver", "failed", "fix", "go", "i1_for", "link_i1", "next_body",
           "next_conf", "offers", "opened", "server_i1", "stage", "step", "step_quiet"]
