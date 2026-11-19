"""part.py — голосующий кворума на шлюзе: по голосующему на зонд (правило — `agent/quorum`), пробы, взгляды, слова
кандидата.

Взгляд сменился (`see`, `uns`; пропуск ответа `sus` не говорится) — `qview` резерву гостевым каналом (взгляд о клоне —
только своему серверу: резерв цель не различает) и своему серверу каналом конфигурации; поля `le` нет, при смене эпохи
ответа слово не шлётся. «Не вижу» кандидату — обязательство «нет» под этой эпохой (переживает перезапуск). Новая
сессия гостевого канала — текущий взгляд о сервере первым словом (у резерва взгляды в памяти). Слова кандидата: `qstate`
— эпоха линии; `qask` — взгляд сразу или после свежих проб; `qtake{e}` — эпоха e + 1 не фактом; `qrel{e}` —
обязательство и поднятая эпоха назад; `qneed` — точка ключа кворума, если сам не вижу сервер и поколение совпало;
`qpause` — «не вижу» не уходит до срока. Неушедшая из сокета проба — моя слепота, а не молчание лидера.

Память — голосующие и их сроки — под одним замком части; запись в базу под ним разрешена (транзакция ядра короткая), а
сеть — нет: слова уходят после замка.
"""
from __future__ import annotations

import dataclasses
import threading
from dataclasses import dataclass
from typing import Final, Mapping, cast

from awgbot.agent.gw.reserve._ctx import Ctx, Parts, log
from awgbot.agent.gw.reserve.records import Given, Pledge, Quorum, ViewMark
from awgbot.agent.gw.reserve.voter.disk import Disk
from awgbot.agent.gw.reserve.voter.doc import Iface, Target
from awgbot.agent.gw.reserve.voter.point import of_gen, print_of, same_q
from awgbot.agent.quorum import api as quorum_api
from awgbot.agent.quorum.model import Adopt, ProbeDue, Timing, Unpledged, Viewed
from awgbot.agent.wire.gwchan.kinds import Json
from awgbot.agent.wire.quorum import words
from awgbot.agent.wire.quorum.nodes import Side
from awgbot.agent.wire.quorum.probe import Probe, Reply, View
from awgbot.agent.wire.quorum.words import QAsk, QNeed, QPause, QRel, QShare, QState, QTake, QView, QWord

ASK_PROBES_S: Final = 15.0                       # опрос кандидата при старом ответе: свежие пробы, взгляд после них

Out = tuple[str, QView | QShare]                 # ("guest" | "server", слово)


@dataclass
class _Entry:
    v: quorum_api.Voter
    timing: Timing
    l: str
    target: Target


class Voters:
    def __init__(self, ctx: Ctx, parts: Parts) -> None:
        self._c: Final = ctx
        self._p: Final = parts
        self._disk: Final = Disk(ctx)
        self._lock: Final = threading.RLock()
        self._v: dict[str, _Entry] = {}
        self._ask_due: dict[str, float] = {}           # зонд → срок взгляда кандидату после свежих проб
        self._probe_now: set[str] = set()              # зонд → проба на ближайшем такте (опрос кандидата)
        self._last_reply: dict[str, float] = {}        # зонд → последний принятый ответ (монотонные часы)
        self._online_prev = False                      # гостевой канал на связи прошлого такта
        self._session_prev: int | None = None          # и номер его сессии

    # ── такт ─────────────────────────────────────────────────────────────────
    def tick(self) -> None:
        now = self._c.mono()
        online, sess = self._p.guest.online(), self._p.guest.session()
        q = self._c.store.quorum()
        # раздела или узла нет — сокеты зондов прочь: пространство зондов снято, а новый раздел с теми же адресами
        # открыл бы пробы из сокета, привязанного к удалённому пространству
        if q is None or not q.probes.get("h"):
            self._p.socks.ensure({})
            self.clear()
            return
        want, _failed = self._p.doc.apply()
        me = self._p.doc.my_node()
        if not me:
            self._p.socks.ensure({})
            return
        self._p.socks.ensure({n: i.node_addr for n, i in want.items()})   # интерфейсы подняты — сокеты следом
        timing = self._p.doc.timing()
        outs: list[Out] = []
        probes: list[tuple[str, bytes, tuple[str, int], int]] = []
        with self._lock:
            for name in [n for n in self._v if n not in want]:
                self._forget(name)
            for name, rec in want.items():
                e = self._v.get(name)
                if e is None or e.timing != timing:
                    if e is not None:
                        log.info("quorum: цифры лидера сменились — голосующий %s заново", name)
                    e = self._make(name, rec, q, me, timing, now)
                due_probe = False
                for st in e.v.tick(now):
                    if isinstance(st, ProbeDue):
                        probes.append(self._probe(name, rec, e, q, me, now))
                        due_probe = True
                    elif isinstance(st, Viewed):
                        outs += self._changed(name, rec, e, q, st.view)
                    elif isinstance(st, Unpledged):
                        self._disk.pledge_put(name, None)
                        log.info("quorum: обязательство «нет» снято по сроку")
                if name in self._probe_now:
                    self._probe_now.discard(name)
                    if not due_probe:
                        probes.append(self._probe(name, rec, e, q, me, now))
                due = self._ask_due.get(name)
                if due is not None and now >= due:
                    self._ask_due.pop(name, None)
                    outs += self._now(name, rec, e, q)
            if online and (not self._online_prev or sess != self._session_prev):
                for name, rec in want.items():
                    e2 = self._v.get(name)
                    if e2 is not None and rec.target == "h" and e2.v.view() != "new":
                        outs += self._now(name, rec, e2, q)
            self._online_prev = online
            if online:
                self._session_prev = sess
        for name, data, to, seq in probes:
            if not self._p.socks.send(name, data, to):
                with self._lock:
                    e3 = self._v.get(name)
                    if e3 is not None:
                        e3.v.unsent(seq, self._c.mono())     # ответа не ждать: время до неё — не молчание лидера
        self._out(outs)

    def _make(self, name: str, rec: Iface, q: Quorum, me: str, timing: Timing, now: float) -> _Entry:
        v = quorum_api.voter(cast(Side, rec.l), me, timing)
        v.start(now)
        votes = self._c.store.votes()
        v.epoch_in(max(q.e, votes.e_known))                 # факт (документ, ответы, qstate)
        if votes.e_take > v.epoch():
            v.raise_to(votes.e_take)                       # поднятая по qtake — отдельно: qrel/state{idle} вернут к факту
        e = _Entry(v, timing, rec.l, rec.target)
        self._v[name] = e
        self._pledge_restore(name, e, votes.pledges.get(name), now)
        return e

    def _pledge_restore(self, name: str, e: _Entry, pledge: Pledge | None, now: float) -> None:
        """Обязательство «нет» переживает перезапуск агента (срок — по отметке)."""
        if pledge is None:
            return
        age = self._c.age(pledge.at)
        # часы стены после перезагрузки могут стоять позади отметки (без батарейки до синхронизации): отрицательный
        # возраст продлил бы обязательство без предела — не дольше pledge_s от старта
        age = e.timing.pledge_s + 1.0 if age is None else max(0.0, age)
        if age >= e.timing.pledge_s:
            self._disk.pledge_put(name, None)
            return
        if pledge.e > e.v.epoch():
            e.v.raise_to(pledge.e)
        if pledge.e < e.v.epoch():
            # линия уже ушла за его эпоху — переезд состоялся: «не скажу «да» под e» больше не о ком
            self._disk.pledge_put(name, None)
            log.info("quorum: обязательство «нет» снято по сроку")
            return
        e.v.said_no(now - age)

    def _probe(self, name: str, rec: Iface, e: _Entry, q: Quorum, me: str,
               now: float) -> tuple[str, bytes, tuple[str, int], int]:
        seq = e.v.probe_out(now, self._c.jitter(e.timing.probe_s))
        p = Probe(cast(Side, rec.l), int(q.g or 1), me, e.v.epoch(), e.v.probe_view(), seq)
        return name, p.encode(), (rec.resp, int(rec.port)), seq

    def _forget(self, name: str) -> None:
        self._v.pop(name, None)
        self._ask_due.pop(name, None)
        self._probe_now.discard(name)
        self._last_reply.pop(name, None)

    def clear(self) -> None:
        with self._lock:
            self._v.clear()
            self._ask_due.clear()
            self._probe_now.clear()
            self._last_reply.clear()

    # ── взгляды ──────────────────────────────────────────────────────────────
    def _changed(self, name: str, rec: Iface, e: _Entry, q: Quorum, w: str) -> list[Out]:
        log.info("quorum: %s — %s", "клон" if rec.target == "r" else "сервер AWG",
                 {"see": "вижу", "sus": "ответ пропущен", "uns": "не вижу"}.get(w, w))
        since = self._c.moment()
        self._disk.view_put(name, ViewMark(w, since, rec.target))
        if w == "sus":
            return []
        return self._say(name, rec, e, q, cast(View, w), since)

    def _now(self, name: str, rec: Iface, e: _Entry, q: Quorum) -> list[Out]:
        """Взгляд сейчас (ответ на опрос, новая сессия): пропуск ответа — «не вижу»."""
        w: View = "uns" if e.v.view() == "sus" else e.v.view()
        mark = self._c.store.votes().views.get(name)
        return self._say(name, rec, e, q, w, mark.since if mark is not None and mark.since else self._c.moment())

    def _say(self, name: str, rec: Iface, e: _Entry, q: Quorum, w: View, since: str) -> list[Out]:
        info = e.v.info() if w == "see" else None
        word = QView(l=cast(Side, rec.l), g=int(q.g), w=w, since=since[:32], e=e.v.epoch(), t=rec.target, i=info)
        if w == "uns":
            e.v.said_no(self._c.mono())                    # «нет» кандидату — обязательство под этой эпохой
            self._disk.pledge_put(name, Pledge(e.v.epoch(), self._c.moment()))
        outs: list[Out] = [] if rec.target == "r" else [("guest", word)]
        return outs + [("server", word)]

    def _out(self, outs: list[Out]) -> None:
        for to, word in outs:
            body = words.encode(word)
            if to == "guest":
                self._p.guest.send(word.KIND, body)
                continue
            try:
                self._c.channel.send("qview", cast("Mapping[str, Json]", body))
            except Exception as e:                        # noqa: BLE001 — отказ канала голосующего не роняет
                log.info("quorum: взгляд своему серверу не ушёл: %s", e)

    # ── ответы на пробы ──────────────────────────────────────────────────────
    def reply_in(self, name: str, data: bytes) -> None:
        r = Reply.parse(data)
        if r is None:
            return
        outs: list[Out] = []
        with self._lock:
            e = self._v.get(name)
            if e is None:
                return
            if int(r.e) > e.v.epoch() and not self._disk.sane(int(r.e), self._epochs()):
                log.warning("quorum: ответ %s несёт эпоху %s далеко впереди известной — эпоха не принята", name, r.e)
                r = dataclasses.replace(r, e=e.v.epoch())  # ответ — жизнь лидера, эпоха — нет
            now = self._c.mono()
            before = e.v.last()
            steps = e.v.reply_in(r, now)
            accepted = e.v.last() is not before
            if accepted:
                self._last_reply[name] = now
            q = self._c.store.quorum()
            rec = self._p.doc.ifaces().get(name) or Iface(name, "", e.l, e.target, "", "", 0)
            for st in steps:
                if isinstance(st, Viewed) and q is not None:
                    outs += self._changed(name, rec, e, q, st.view)
                elif isinstance(st, Adopt):
                    # эпоха из ответа (клона у резерва — после взятия) — факт линии: всем голосующим и на диск;
                    # иначе пробы к основе на её сервере шли бы с прежней и она набрала бы «да»
                    self._epoch_in(e.v.epoch())
                    log.info("quorum: ответ %s несёт эпоху %s — принята",
                             "клона" if e.target == "r" else "сервера AWG", e.v.epoch())
            if accepted:
                self._disk.epoch_persist(int(r.e))         # факт догнал поднятую по qtake — та с диска прочь
        self._out(outs)

    # ── эпоха ────────────────────────────────────────────────────────────────
    def _epochs(self) -> list[int]:
        return [e.v.epoch() for e in self._v.values()]

    def _epoch_in(self, e: int) -> None:
        if not self._disk.sane(e, self._epochs()):
            log.warning("quorum: эпоха %s далеко впереди известной — не принята", e)
            return
        for ent in self._v.values():
            ent.v.epoch_in(e)
        self._disk.epoch_persist(e)

    def epoch_in(self, e: int) -> None:
        with self._lock:
            self._epoch_in(int(e))

    def settle(self) -> None:
        """Резерв сказал `state{idle}`: пользователей основы у него нет — эпоха, поднятая по `qtake` без факта, назад
        к факту, и на диске тоже (голосующего ещё может не быть)."""
        with self._lock:
            for ent in self._v.values():
                if ent.v.rollback():
                    log.warning("quorum: пользователей основы у резерва нет — эпоха снова %s (поднятую по qtake снял)",
                                ent.v.epoch())
            self._disk.take_unpersist()

    # ── слова кандидата ──────────────────────────────────────────────────────
    def word_in(self, word: QWord, target: Target) -> None:
        q = self._c.store.quorum()
        if q is None or getattr(word, "l", "") != q.l:
            return
        name = f"awgq{q.l}{target}"
        outs: list[Out] = []
        released = False
        with self._lock:
            if isinstance(word, QState):
                if word.e:
                    self._epoch_in(int(word.e))
                return
            e = self._v.get(name)
            if e is None:
                released = self._without_voter(name, word)
            elif isinstance(word, QAsk):
                outs = self._asked(name, e, q)
            elif isinstance(word, QTake):
                if not self._disk.sane(int(word.e) + 1, self._epochs()):
                    log.warning("quorum: qtake под эпоху %s далеко впереди известной — не принят", int(word.e) + 1)
                    return
                e.v.take(int(word.e))
                self._disk.take_persist(e.v.epoch())
                self._disk.pledge_put(name, None)
                log.warning("quorum: кандидат забирает основу под эпоху %s — обязательство снято", e.v.epoch())
            elif isinstance(word, QRel):
                before = e.v.epoch()
                if e.v.release(int(word.e)):
                    self._disk.pledge_put(name, None)
                    if e.v.epoch() < before:
                        # «забираю» отменено: эпоха, поднятая по qtake без факта, — назад, на диске тоже
                        self._disk.take_unpersist()
                        log.warning("quorum: «забираю» под эпоху %s отменено (qrel) — эпоха снова %s", before,
                                    e.v.epoch())
                    else:
                        log.info("quorum: обязательство «нет» под эпохой %s снято (qrel)", word.e)
                released = True
            elif isinstance(word, QNeed):
                outs = self._need(q, e, word)
            elif isinstance(word, QPause):
                e.v.pause(self._c.mono(), words.pause_seconds(int(word.dur), word.until, self._c.now(),
                                                              self._c.clock.parse))
                log.info("quorum: сервер AWG просит паузу до %s", word.until)
        if released:
            self._p.forward.share_released()               # «не забираю» до начала попытки — точка не понадобится
        self._out(outs)

    def _without_voter(self, name: str, word: QWord) -> bool:
        """Слово кандидата до создания голосующего (первый такт после перезапуска): `qtake{e}` — эпоха e + 1 на диск,
        обязательство снято; `qrel{e}` — обязательство под той эпохой и поднятая эпоха прочь. Ответ — был ли `qrel`."""
        if isinstance(word, QTake) and self._disk.sane(int(word.e) + 1, self._epochs()):
            self._disk.take_persist(int(word.e) + 1)
            self._disk.pledge_put(name, None)
            log.warning("quorum: кандидат забирает основу под эпоху %s (голосующего ещё нет) — записано, "
                        "обязательство снято", int(word.e) + 1)
            return False
        if isinstance(word, QRel):
            votes = self._c.store.votes()
            pledge = votes.pledges.get(name)
            if pledge is not None and pledge.e == int(word.e):
                self._disk.pledge_put(name, None)
                log.info("quorum: обязательство «нет» под эпохой %s снято (qrel, голосующего ещё нет)", word.e)
            if votes.e_take == int(word.e) + 1:
                self._disk.take_unpersist()
                log.warning("quorum: «забираю» под эпоху %s отменено (qrel, голосующего ещё нет)", int(word.e) + 1)
            return True
        return False

    def _asked(self, name: str, e: _Entry, q: Quorum) -> list[Out]:
        """`qask`: «не вижу» или пропуск — взгляд сразу; «вижу» со свежим ответом — сразу; со старым — свежие пробы и
        взгляд после них."""
        now = self._c.mono()
        rec = self._p.doc.ifaces().get(name) or Iface(name, "", e.l, e.target, "", "", 0)
        last = self._last_reply.get(name)
        view = e.v.view()
        if view in ("uns", "sus") or (view == "see" and last is not None and now - last <= e.timing.fresh_s):
            return self._now(name, rec, e, q)
        self._probe_now.add(name)
        self._ask_due[name] = now + ASK_PROBES_S
        log.info("quorum: опрос кандидата — свежие пробы сервера AWG")
        return []

    def _need(self, q: Quorum, e: _Entry, word: QNeed) -> list[Out]:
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
        with self._c.store.tx():
            self._p.forward.share_given()                  # отметку читает слово state{idle, why}
            votes = self._c.store.votes()                  # факт для основы — снимком: точка какого многочлена ушла
            votes.point_given = Given(int(word.q_gen), self._c.moment(), qf)
            self._c.store.votes_put(votes)
        return [("guest", QShare(l=cast(Side, q.l), q_gen=int(word.q_gen), x=int(point.x), y=point.y, qf=qf))]

    # ── чтения ───────────────────────────────────────────────────────────────
    def view_of(self, name: str) -> tuple[View | None, int | None]:
        """Взгляд и эпоха голосующего зонда; голосующего нет — (None, None). Без замка части: снимок серверу монитор
        читает в своей транзакции, а такт голосующего под замком ждёт замка записи базы — взаимное ожидание; чтение
        одного голосующего из словаря и двух его полей целостно и так."""
        e = self._v.get(name)
        return (e.v.view(), e.v.epoch()) if e is not None else (None, None)

    def own_view(self) -> tuple[str, str]:
        """Свой взгляд зонда на сервер линии и с какого момента; пусто — зонда нет."""
        q = self._c.store.quorum()
        if q is None:
            return "", ""
        name = f"awgq{q.l}h"
        mark = self._c.store.votes().views.get(name)
        w, _e = self.view_of(name)
        since = mark.since if mark is not None else ""
        if w is not None:
            return str(w), since
        return (mark.w if mark is not None else ""), since

    def server_seen(self) -> bool:
        return self.own_view()[0] == "see"


__all__ = ["ASK_PROBES_S", "Out", "Voters"]
