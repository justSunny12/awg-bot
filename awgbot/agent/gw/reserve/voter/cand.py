"""cand.py — слова кандидата голосующему шлюза и ответы на них.

Цель слова — по каналу: от резерва (гостевой канал) — о своём сервере, от своего сервера (канал конфигурации) — о
его клоне; ответ уходит тем же каналом и только спросившему. `qstate` — эпоха линии (факт). `qask{e, n}` — `qview{n}`
сразу, взглядом как есть (пропуск — `sus`, после старта — `new`): проб опрос не вызывает и не откладывается;
голосующего цели нет — ответа нет. Эпоха опроса больше известной — факт, как из `qstate`, и раньше ответа:
обязательство «нет» этого ответа ложится уже под ней (кандидат решает под эпохой, которую назвал лидеру сам, а
лидер мог умереть, не донеся её до шлюзов); принимается и без голосующего цели — в запись. `qtake{e, n, how}`: по
голосам — решает машина (`Voter.take`); «да» — поднятая эпоха в запись, затем запись на диск целиком
(`Store.to_disk`), и только потом `qtake_ok`: слово обещает кандидату записанное, и до возврата `to_disk` оно не
уходит (диск отказал — слова нет, кандидат повторит). Голосующего ещё нет (перезапуск между записью и ответом) —
ответ по записи. По коду администратора — эпоха без условий и без ответа.
`qrel{e}` — поднятая `qtake{e}` эпоха назад к факту, из записи тоже. Обязательство «нет» ни `qtake`, ни `qrel` не
трогают: оно кончается только сроком. `qneed` — точка ключа кворума, если сам не вижу сервер и поколение совпало;
`qpause` — «не вижу» не наступает до срока.

Память голосующих — под замком части, запись в базу под ним разрешена; `to_disk` и слова — после него (сеть и
синхронизация диска под замком памяти задержали бы пробы).
"""
from __future__ import annotations

from typing import TYPE_CHECKING, cast

from awgbot.agent.gw.reserve._ctx import log
from awgbot.agent.gw.reserve.records import Given, Quorum
from awgbot.agent.gw.reserve.voter.doc import Target
from awgbot.agent.gw.reserve.voter.point import of_gen, print_of, same_q
from awgbot.agent.wire.quorum import words
from awgbot.agent.wire.quorum.nodes import Side
from awgbot.agent.wire.quorum.words import (QAsk, QNeed, QPause, QRel, QShare, QState, QTake, QTakeNo, QTakeOk, QWord,
                                            TakeWhy)

if TYPE_CHECKING:
    from awgbot.agent.gw.reserve.voter.part import Entry, Out, Via, Voters


def word_in(vs: "Voters", word: QWord, target: Target) -> None:
    c = vs.ctx
    q = c.store.quorum()
    if q is None or getattr(word, "l", "") != q.l:
        return
    name = f"awgq{q.l}{target}"
    via: Via = "guest" if target == "h" else "server"
    outs: list[Out] = []
    released = sync = False
    with vs.order:
        with vs.lock:
            if isinstance(word, QState):
                if word.e:
                    vs.fact(int(word.e))
                return
            if isinstance(word, QAsk) and word.e:
                vs.fact(int(word.e))                       # раньше ответа: «нет» — обязательством под ней
            e = vs.entries.get(name)
            if isinstance(word, QAsk):
                if e is not None:
                    outs = vs.say(name, e, e.v.view(), vs.since(name), c.mono(), n=int(word.n), to=(via,))
            elif isinstance(word, QTake):
                answer = _take(vs, e, word)
                if answer is not None:
                    outs, sync = [(via, answer)], isinstance(answer, QTakeOk)
            elif isinstance(word, QRel):
                _rel(vs, e, word)
                released = True
            elif e is None:
                pass
            elif isinstance(word, QNeed):
                outs = _need(vs, q, e, word)
            elif isinstance(word, QPause):
                e.v.pause(c.mono(), words.pause_seconds(int(word.dur), word.until, c.now(), c.clock.parse))
                log.info("quorum: сервер AWG просит паузу до %s", word.until)
        if sync:
            try:
                c.store.to_disk()                         # вне замка памяти и вне транзакции
            except Exception as ex:                       # noqa: BLE001 — диск отказал: записанного не обещаю
                log.warning("quorum: запись на диск не прошла — «забираю» не подтверждено: %s", ex)
                outs = []
        vs.out(outs)
    if released:
        vs.parts.forward.share_released()                  # «не забираю» до начала попытки — точка не понадобится


def _take(vs: "Voters", e: "Entry | None", word: QTake) -> QTakeOk | QTakeNo | None:
    """`qtake` под замком части. Ответ — слово кандидату; `None` — ответа нет (не принято или по коду)."""
    asked, up = int(word.e), int(word.e) + 1
    if not vs.disk.sane(up, vs.epochs()):
        log.warning("quorum: qtake под эпоху %s далеко впереди известной — не принят", up)
        return None
    side = word.l
    if word.how == "code":
        if e is None:
            vs.disk.take_persist(up)                       # голосующего ещё нет — поднимет при создании
        else:
            e.v.take(asked, "code", vs.ctx.mono())
            if e.v.epoch() == up:
                vs.disk.take_persist(up)
        log.warning("quorum: кандидат забирает основу по коду администратора под эпоху %s", up)
        return None
    why: TakeWhy
    if e is None:
        # перезапуск между записью и ответом: «да» уже записано — подтверждаю по записи; иначе обязательства нет
        if vs.ctx.store.votes().e_take == up:
            return QTakeOk(l=side, e=asked, n=int(word.n))
        why = "lapsed"
    else:
        got = e.v.take(asked, "vote", vs.ctx.mono())
        if got == "ok":
            vs.disk.take_persist(up)                       # своя фиксация; на диск — после замка, до слова
            log.warning("quorum: кандидат забирает основу под эпоху %s — подтверждаю", up)
            return QTakeOk(l=side, e=asked, n=int(word.n))
        why = got
    log.info("quorum: кандидат забирает основу под эпоху %s — не подтверждаю (%s)", up, why)
    return QTakeNo(l=side, e=asked, n=int(word.n), why=why)


def _rel(vs: "Voters", e: "Entry | None", word: QRel) -> None:
    """`qrel{e}` под замком части: поднятая `qtake{e}` эпоха — назад к факту, из записи прочь."""
    if e is None:
        if vs.ctx.store.votes().e_take == int(word.e) + 1:
            vs.disk.take_unpersist()
            log.warning("quorum: «забираю» под эпоху %s отменено (qrel, голосующего ещё нет)", int(word.e) + 1)
        return
    if e.v.release(int(word.e)):
        vs.disk.take_unpersist()
        log.warning("quorum: «забираю» под эпоху %s отменено (qrel) — эпоха снова %s", int(word.e) + 1, e.v.epoch())


def _need(vs: "Voters", q: Quorum, e: "Entry", word: QNeed) -> "list[Out]":
    c = vs.ctx
    point = of_gen(q.point, q.point_prev, int(word.q_gen), word.qf)
    if e.v.view() != "uns":
        log.info("quorum: кандидат просит точку (с %s), а сервер AWG виден — отказ", word.since)
        return []
    if not point.y or not same_q(point, int(word.q_gen), word.qf):
        log.warning("quorum: кандидат просит точку поколения %s, у меня %s (или многочлен другой) — отказ",
                    word.q_gen, point.q_gen)
        return []
    qf = print_of(point.qf)
    log.warning("quorum: отдаю точку ключа кворума кандидату (сервер AWG не отвечает с %s)", word.since)
    with c.store.tx():
        vs.parts.forward.share_given()                     # отметку читает слово state{idle, why}
        votes = c.store.votes()                            # факт для основы — снимком: точка какого многочлена ушла
        votes.point_given = Given(int(word.q_gen), c.moment(), qf)
        c.store.votes_put(votes)
    return [("guest", QShare(l=cast(Side, q.l), q_gen=int(word.q_gen), x=int(point.x), y=point.y, qf=qf))]


__all__ = ["word_in"]
