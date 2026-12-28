"""inbound.py — обычная сессия пригодного слота: открытие, раздача слов шлюза частям и верхним, закрытие.

Открытие (первое `hello` линии сервера): сессия встаёт в реестр (прежняя того же слота закрыта), запись о сессии и
снятие «чужой линии» — одной транзакцией; затем первым шагом — часть смены ключей (`Words.opened`: незавершённая
смена фиксируется до любого слова сервера, шлюз закрепляет выбор по первому слову; «не сейчас» — часть закрывает
сессию сама, `ChannelPart.drop`, шлюз придёт снова); первое слово сервера — `role` с нонсом; дальше — что части
отдают шлюзу сразу: что шлюз сообщает и что ему раздают (копия настроек, фиды, записи соседей, свои списки),
документ, линк, сопряжение, уведомления шлюза (слов на открытии нет), смена ключей (её слова, собранные первым
шагом), затем верхние (`Rider.opened`:
набор обновлений, резервная копия, переход). Порядок тот же, что у 4.2.0.

Каждое слово шлюза сначала меряет расхождение часов (`skew.py`), затем идёт по виду: проба `ping` — ответ `pong`
самим каналом; ответ на вызов агента `ret` — самому каналу
(`calls.py`); часть, назвавшая вид (`Words.kinds`; тело — с `ts`
конверта), иначе верхний модуль семейства вида (`Rider.family`).
Ответные слова уходят той же сессии сразу и по порядку. Незнакомый вид (и вид без исполнителя) — строка журнала раз на вид за сессию; обязательное поле не по форме — слово отброшено строкой
журнала, сессия цела. Сбой части на слове — отказ сессии (строка журнала), а не падение слушателя: шлюз придёт
снова. Строка не принята конвертом (подпись, повтор, порча) — отказ сессии с кодом.
"""
from __future__ import annotations

import logging
from typing import Callable, Mapping, Sequence

from awgbot.agent.kernel.wiring import AssemblyError
from awgbot.agent.slots._ctx import Ctx
from awgbot.agent.slots._ports import Out, Words
from awgbot.agent.slots.needs import Rider
from awgbot.agent.slots.channel import line as line_state
from awgbot.agent.slots.channel.calls import Calls
from awgbot.agent.slots.channel import record, skew
from awgbot.agent.slots.channel.registry import Registry
from awgbot.agent.slots.channel.session import Ended, Sess
from awgbot.agent.slots.model import SlotId
from awgbot.agent.wire import envelope
from awgbot.agent.wire.sockconn import TooLong
from awgbot.agent.wire.gwchan import kinds
from awgbot.agent.wire.gwchan.kinds import Json, Message
from awgbot.proto.types import VERSION_MAX, Version

log = logging.getLogger("awgbot.agent.slots")

# части, чьи слова возит канал, в порядке «что шлюзу сразу» после `role`; смена ключей — первым шагом и последней
PARTS = ("gw", "cfg", "join", "notes", "rekey")
# слова шлюза — самому каналу (проба жизни сервера, ответ на вызов агента): часть, назвавшая такое, — ошибка сборки,
# а не выбор «кто первый»
OWN = frozenset({"ping", "ret"})


def providers(ctx: Ctx) -> list[tuple[str, Words]]:
    """Части по порядку `PARTS`; часть, чьих слов не узнать (сбой сборки), — мимо со строкой журнала."""
    p = ctx.parts
    get: Mapping[str, Callable[[], Words]] = {"gw": lambda: p.gw.words(), "cfg": lambda: p.cfg.words(),
                                              "join": lambda: p.join.words(), "notes": lambda: p.notes,
                                              "rekey": lambda: p.rekey.words()}
    out: list[tuple[str, Words]] = []
    for name in PARTS:
        try:
            out.append((name, get[name]()))
        except Exception as e:                            # noqa: BLE001 — без одной части канал всё равно нужен
            if ctx.live.tell_once(f"words:{name}:{e}"):
                log.warning("slots: слова части %s каналу не отданы: %s", name, e)
    return out


def table(ctx: Ctx, parts: Sequence[tuple[str, Words]]) -> dict[str, Words]:
    """Вид слова шлюза → часть; два исполнителя одного вида — первый по порядку (строка журнала); слово самого
    канала (`OWN`) в перечне части — `AssemblyError`."""
    out: dict[str, Words] = {}
    for name, words in parts:
        for kind in words.kinds():
            if kind in OWN:
                raise AssemblyError(f"часть {name} назвала слово канала {kind}")
            if kind in out:
                if ctx.live.tell_once(f"words_twice:{kind}"):
                    log.warning("slots: вид %s назвали две части — берёт первая, не %s", kind, name)
                continue
            out[kind] = words
    return out


def riders(ctx: Ctx) -> tuple[Rider, ...]:
    try:
        return ctx.riders.get()
    except Exception as e:                                # noqa: BLE001 — сборка без верхних: слова их семейств мимо
        if ctx.live.tell_once(f"riders:{e}"):
            log.warning("slots: верхние модули канала не привязаны: %s", e)
        return ()


def emit(ctx: Ctx, sess: Sess, outs: Sequence[Out]) -> bool:
    """Слова той же сессии по порядку; ответ — ушли ли все. Отказ сопряжения `join_refused` — последнее слово
    сессии сопряжения: после него она закрыта."""
    now = ctx.clock.now().timestamp()
    for kind, body in outs:
        if not sess.send(kind, body, now):
            return False
        if sess.kind == "join" and kind == "join_refused":
            sess.close()
    return True


def unknown(sess: Sess, kind: object) -> None:
    name = str(kind)[:32]
    if name in sess.unknown:
        return
    sess.unknown.add(name)
    log.info("slots: слот %s прислал незнакомое %r — пропускаю", sess.slot, name)


def run(ctx: Ctx, reg: Registry, sess: Sess, hello: Message, role: Callable[[Sess], bool], calls: Calls) -> None:
    """Обычная сессия от принятого `hello` до конца (в потоке соединения)."""
    slot = SlotId(sess.slot)
    parts: list[tuple[str, Words]] = []
    ups: tuple[Rider, ...] = ()
    took = False                                          # вытеснила открытую сессию слота
    try:
        # смена сессий слота — по очереди: закрытие прежней (запись, `closed` частей) не идёт поперёк открытия новой
        with reg.turn(slot):
            old = reg.put(sess)
            if old is not None:
                took = old.opened
                old.close()
                log.info("slots: новая сессия слота %s вытеснила прежнюю", slot)
            if not record.opened(ctx, slot, sess.agent, sess.line, lambda: line_state.back(ctx, slot, sess.agent)):
                log.info("slots: слот %s снят, пока шлюз здоровался — закрываю", slot)
                return
            sess.opened = True
            skew.opened(ctx, sess)
            proto = hello.body.get("proto")
            log.info("slots: слот %s на связи (выпуск %s%s)", slot, sess.agent,
                     "" if proto == envelope.PROTO else f", конверт {proto!r} при своём {envelope.PROTO}")
            parts = providers(ctx)
            ups = riders(ctx)
            if not _open(ctx, sess, hello, parts, ups, role):
                return
        _loop(ctx, sess, table(ctx, parts), ups, calls)
    except Exception as e:                                # noqa: BLE001 — сбой части — отказ сессии, не слушателя
        log.warning("slots: сессия слота %s закрыта сбоем: %s", slot, e)
    finally:
        sess.close()
        calls.closed(sess)
        with reg.turn(slot):
            # вытесненная сессия своего закрытия не пишет и частям не сообщает: слот уже у новой; новая, что сама не
            # открылась (отказ базы, сбой частей), закрывает за вытесненную — иначе запись о сессии и память частей
            # и верхних жили бы до следующего подключения шлюза
            if reg.off(sess) and (sess.opened or took):
                try:
                    record.closed(ctx, slot)
                except Exception as e:                    # noqa: BLE001 — память частей и верхних — всё равно прочь
                    log.warning("slots: закрытие сессии слота %s не записано: %s", slot, e)
                _closed(ctx, slot, parts if sess.opened else providers(ctx), ups if sess.opened else riders(ctx))
        log.info("slots: сессия слота %s закрыта", slot)


def _open(ctx: Ctx, sess: Sess, hello: Message, parts: Sequence[tuple[str, Words]], ups: Sequence[Rider],
          role: Callable[[Sess], bool]) -> bool:
    slot = SlotId(sess.slot)
    by = dict(parts)
    rekey = by.get("rekey")
    held: Sequence[Out] = rekey.opened(slot, hello) if rekey is not None else ()
    if not sess.alive:
        log.info("slots: слот %s пришёл посреди переключения ключей — закрыто, придёт снова", slot)
        return False
    if not role(sess):
        return False
    for name, words in parts:
        if name != "rekey" and not (emit(ctx, sess, words.opened(slot, hello)) and sess.alive):
            return False
    if not (emit(ctx, sess, held) and sess.alive):
        return False
    for up in ups:
        if not (emit(ctx, sess, up.opened(slot, Version(sess.agent[:VERSION_MAX]))) and sess.alive):
            return False
    return True


def _loop(ctx: Ctx, sess: Sess, by_kind: Mapping[str, Words], ups: Sequence[Rider], calls: Calls) -> None:
    slot = SlotId(sess.slot)
    while sess.alive:
        try:
            raw = sess.recv(None)
        except Ended:
            return
        except TooLong:
            log.warning("slots: слот %s прислал строку длиннее предела", slot)
            record.fault(ctx, slot, "too_long")
            return
        except envelope.EnvelopeError as e:
            log.warning("slots: слот %s — строка не принята: %s", slot, e.code)
            record.fault(ctx, slot, e.code)
            return
        if raw is None:
            continue
        if not emit(ctx, sess, skew.heard(ctx, sess, raw)):
            return
        msg = _parse(sess, raw)
        if msg is None:
            continue
        if msg.kind == "ping":
            # проба шлюза: молчание на неё шлюз сочтёт отказом сервера и порвёт сессию
            if not emit(ctx, sess, (("pong", {}),)):
                return
            continue
        if msg.kind == "ret":
            calls.ret(sess, msg.body)
            continue
        words = by_kind.get(msg.kind)
        if words is not None:
            outs: Sequence[Out] = words.word(slot, stamped(msg, raw))
        else:
            family = kinds.family(msg.kind)
            up = next((u for u in ups if u.family == family), None)
            if up is None:
                unknown(sess, msg.kind)
                continue
            outs = up.word(slot, msg)
        if not emit(ctx, sess, outs):
            return


def stamped(msg: Message, raw: Mapping[str, Json]) -> Message:
    """Слово части — с `ts` конверта в теле: момент отправки по часам шлюза (справочно; у снимка это и
    есть его поле `ts`, как в 4.2.0). Разбор словаря поля конверта отбрасывает."""
    ts = raw.get("ts")
    if ts is None:
        return msg
    return Message(kind=msg.kind, body={**msg.body, "ts": ts})


def _parse(sess: Sess, raw: Mapping[str, Json]) -> Message | None:
    try:
        return kinds.parse("gateway", raw)
    except kinds.WordError as e:
        if e.why in ("unknown_kind", "side"):
            unknown(sess, raw.get("t"))
        else:
            log.info("slots: слот %s — слово %r отброшено: поле %s (%s)", sess.slot, str(raw.get("t"))[:32],
                     e.field, e.why)
        return None


def _closed(ctx: Ctx, slot: SlotId, parts: Sequence[tuple[str, Words]], ups: Sequence[Rider]) -> None:
    for name, words in parts:
        try:
            words.closed(slot)
        except Exception as e:                            # noqa: BLE001 — закрытие у прочих всё равно идёт
            log.warning("slots: часть %s на закрытии сессии слота %s: %s", name, slot, e)
    for up in ups:
        try:
            up.closed(slot)
        except Exception as e:                            # noqa: BLE001
            log.warning("slots: верхний модуль %s на закрытии сессии слота %s: %s", up.family, slot, e)


__all__ = ["OWN", "PARTS", "emit", "providers", "riders", "run", "stamped", "table", "unknown"]
