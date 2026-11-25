"""part.py — голосующий кворума на шлюзе: по голосующему на зонд (правило — `agent/quorum`), сроки, пробы, взгляды.

Сроки голосующих исполняет долгая задача `gw.reserve.probes` (`run`): оборот — ожидание ответа не дольше ближайшего
срока машины (`Voter.deadline`) и не дольше шага `POLL_S` (новый сокет, слово кандидата, остановка), затем ответы,
затем сроки. Шкала обнаружения от такта не зависит; такт (`tick`) держит зонды и сокеты по разделу, создаёт и снимает
голосующих, говорит взгляд первым словом новой сессии гостевого канала и остаётся запасным путём тех же сроков.
Раздел без цифр лидера — голосующих нет: умолчаний вместо цифр у шлюза нет.

Шаги машины исполняет одна функция (`_steps`), откуда бы ни пришёл повод — оборот, такт, ответ: проба (интервал до
следующей плановой — `probe_s` ± 40 %), отметка взгляда и слово (`see`, `uns`; пропуск ответа `sus` не говорится),
запись обязательства прочь, эпоха-факт всем голосующим. Взгляд о своём сервере — резерву гостевым каналом и своему
серверу каналом конфигурации, о клоне — только своему серверу (резерв цель не различает). Перед каждым `qview{uns}`
— обязательство «нет»: срок в памяти машины по монотонным часам, на диске — только эпоха, и пишется она до слова.
Неушедшая из сокета проба — своя слепота, а не молчание лидера. Слова кандидата — `cand.py`.

Два замка. `lock` — память части (голосующие); запись в базу под ним разрешена (транзакция ядра короткая), сеть —
нет. `order` — один шаг целиком, с пробами и словами после `lock`: оборот задачи, такт и поток гостевого канала не
перемешивают слова (иначе «вижу» могло бы уйти после более позднего «не вижу»).
"""
from __future__ import annotations

import dataclasses
import threading
from dataclasses import dataclass
from typing import Final, Literal, Mapping, Sequence, cast

from awgbot.agent.gw.reserve._ctx import Ctx, Parts, log
from awgbot.agent.gw.reserve._net import POLL_S
from awgbot.agent.gw.reserve.records import Quorum, ViewMark
from awgbot.agent.gw.reserve.voter import cand
from awgbot.agent.gw.reserve.voter.disk import Disk
from awgbot.agent.gw.reserve.voter.doc import Iface, Target
from awgbot.agent.quorum import api as quorum_api
from awgbot.agent.quorum.model import Adopt, ProbeDue, Timing, Unpledged, Viewed, VoterStep
from awgbot.agent.wire.gwchan.kinds import Json
from awgbot.agent.wire.quorum import words
from awgbot.agent.wire.quorum.nodes import Side
from awgbot.agent.wire.quorum.probe import Probe, Reply, View
from awgbot.agent.wire.quorum.words import QShare, QTakeNo, QTakeOk, QView, QWord

Via = Literal["guest", "server"]                 # гостевой канал (резерву) | канал конфигурации (своему серверу)
Out = tuple[Via, QView | QShare | QTakeOk | QTakeNo]
Shot = tuple[str, bytes, tuple[str, int], int]   # зонд, проба, ответчик, номер пробы


@dataclass
class Entry:
    v: quorum_api.Voter
    timing: Timing
    l: str
    target: Target
    me: str                                      # свой узел, поколение состава и ответчик — что нужно пробе и слову:
    g: int                                       # оборот задачи раздел из базы не читает, их освежает такт
    resp: str
    port: int


class Voters:
    def __init__(self, ctx: Ctx, parts: Parts) -> None:
        self.ctx: Final = ctx
        self.parts: Final = parts
        self.disk: Final = Disk(ctx)
        self.order: Final = threading.RLock()
        self.lock: Final = threading.RLock()
        self.entries: dict[str, Entry] = {}
        self._online_prev = False                      # гостевой канал на связи прошлого такта
        self._session_prev: int | None = None          # и номер его сессии

    # ── задача приёма ответов ────────────────────────────────────────────────
    def run(self, stop: threading.Event) -> None:
        """Долгая задача: обороты, пока процесс не остановлен; на выходе сокеты зондов закрыты."""
        try:
            while not stop.is_set():
                try:
                    self.turn()
                except Exception as e:                    # noqa: BLE001 — сбой оборота задачу не роняет
                    log.warning("quorum: оборот задачи зондов: %s", e)
                    stop.wait(POLL_S)                     # сбой до ожидания ответа — не горячий круг
        finally:
            self.parts.socks.close()

    def turn(self) -> None:
        """Один оборот: ожидание ответа до ближайшего срока → ответы голосующим → сроки."""
        self.parts.socks.receive(self.wait_s())
        self.due()

    def wait_s(self) -> float:
        """Сколько оборот ждёт ответа: до ближайшего срока голосующих, не дольше шага и не меньше нуля."""
        now = self.ctx.mono()
        with self.lock:
            terms = [e.v.deadline(now) for e in self.entries.values()]
        return max(0.0, min([POLL_S] + [t - now for t in terms if t is not None]))

    def due(self) -> None:
        """Сроки: шаги голосующих, чей срок пришёл."""
        outs: list[Out] = []
        shots: list[Shot] = []
        with self.order:
            with self.lock:
                self._due(self.ctx.mono(), outs, shots)
            self._emit(outs, shots)

    def _due(self, now: float, outs: list[Out], shots: list[Shot]) -> None:
        for name, e in list(self.entries.items()):
            self._steps(name, e, e.v.tick(now), now, outs, shots)

    def _steps(self, name: str, e: Entry, steps: Sequence[VoterStep], now: float, outs: list[Out],
               shots: list[Shot]) -> None:
        """Шаги машины — под замком части; пробы и слова копятся и уходят после него."""
        for st in steps:
            if isinstance(st, ProbeDue):
                seq = e.v.probe_out(now, self.ctx.jitter(e.timing.probe_s))
                p = Probe(cast(Side, e.l), int(e.g or 1), e.me, e.v.epoch(), e.v.probe_view(), seq)
                shots.append((name, p.encode(), (e.resp, int(e.port)), seq))
            elif isinstance(st, Viewed):
                outs += self._changed(name, e, st.view, now)
            elif isinstance(st, Unpledged):
                self.disk.pledge_put(name, None)
                log.info("quorum: обязательство «нет» снято")
            elif isinstance(st, Adopt):
                # эпоха из ответа (клона у резерва — после взятия) — факт линии: всем голосующим и на диск;
                # иначе пробы к основе на её сервере шли бы с прежней и она набрала бы «да»
                self.fact(int(st.epoch))
                log.info("quorum: ответ %s несёт эпоху %s — принята", "клона" if e.target == "r" else "сервера AWG",
                         st.epoch)

    def _emit(self, outs: list[Out], shots: list[Shot]) -> None:
        for name, data, to, seq in shots:
            if not self.parts.socks.send(name, data, to):
                with self.lock:
                    e = self.entries.get(name)
                    if e is not None:
                        e.v.unsent(seq, self.ctx.mono())     # ответа не ждать: время до неё — не молчание лидера
        self.out(outs)

    # ── такт ─────────────────────────────────────────────────────────────────
    def tick(self) -> None:
        c, p = self.ctx, self.parts
        online, sess = p.guest.online(), p.guest.session()
        q = c.store.quorum()
        # раздела или узла нет — сокеты зондов прочь: пространство зондов снято, а новый раздел с теми же адресами
        # открыл бы пробы из сокета, привязанного к удалённому пространству
        if q is None or not q.probes.get("h"):
            p.socks.ensure({})
            self.clear()
            return
        want, _failed = p.doc.apply()
        me = p.doc.my_node()
        if not me:
            p.socks.ensure({})
            self.clear()                                  # сроки идут задачей: голосующий без узла слал бы слова
            return
        p.socks.ensure({n: i.node_addr for n, i in want.items()})   # интерфейсы подняты — сокеты следом
        timing = p.doc.timing()
        if timing is None:
            self.clear()                                  # цифр лидера нет — не голосую: зонды и сокеты стоят
            return
        outs: list[Out] = []
        shots: list[Shot] = []
        with self.order:
            with self.lock:
                now = c.mono()
                for name in [n for n in self.entries if n not in want]:
                    self.entries.pop(name, None)
                for name, rec in want.items():
                    e = self.entries.get(name)
                    if e is None or e.timing != timing:
                        if e is not None:
                            log.info("quorum: цифры лидера сменились — голосующий %s заново", name)
                        self._make(name, rec, q, me, timing, now)
                    else:
                        e.me, e.g, e.resp, e.port = me, int(q.g), rec.resp, int(rec.port)
                self._due(now, outs, shots)               # запасной путь сроков: задача могла не подняться
                if online and (not self._online_prev or sess != self._session_prev):
                    # у резерва взгляды в памяти: новой сессии — текущий взгляд о сервере первым словом
                    for name, e2 in self.entries.items():
                        if e2.target == "h" and e2.v.view() in ("see", "uns"):
                            outs += self.say(name, e2, e2.v.view(), self.since(name), now)
                self._online_prev = online
                if online:
                    self._session_prev = sess
            self._emit(outs, shots)

    def _make(self, name: str, rec: Iface, q: Quorum, me: str, timing: Timing, now: float) -> Entry:
        v = quorum_api.voter(cast(Side, rec.l), me, timing)
        v.start(now)
        votes = self.ctx.store.votes()
        fact = max(q.e, votes.e_known)                     # факт (документ, ответы, qstate)
        v.epoch_in(fact)
        if votes.e_take > v.epoch():
            v.raise_to(votes.e_take)                       # поднятая по qtake — отдельно: qrel/state{idle} вернут к факту
        e = Entry(v, timing, rec.l, rec.target, me, int(q.g), rec.resp, int(rec.port))
        self.entries[name] = e
        pledge = votes.pledges.get(name)
        if pledge is not None:
            if pledge.e < fact:
                # линия уже ушла за его эпоху — переезд состоялся: «не скажу «да» под e» больше не о ком
                self.disk.pledge_put(name, None)
            else:
                # момент «нет» на диске не хранится: часам стены веры нет — полный срок от создания
                v.pledge_restore(pledge.e, now)
        return e

    def clear(self) -> None:
        with self.lock:
            self.entries.clear()

    # ── взгляды ──────────────────────────────────────────────────────────────
    def _changed(self, name: str, e: Entry, w: Literal["see", "sus", "uns"], now: float) -> list[Out]:
        log.info("quorum: %s — %s", "клон" if e.target == "r" else "сервер AWG",
                 {"see": "вижу", "sus": "ответ пропущен", "uns": "не вижу"}.get(w, w))
        since = self.ctx.moment()
        self.disk.view_put(name, ViewMark(w, since, e.target))
        if w == "sus":
            return []
        return self.say(name, e, w, since, now)

    def since(self, name: str) -> str:
        """С какого момента держится взгляд зонда (отметка записи); отметки нет — сейчас."""
        mark = self.ctx.store.votes().views.get(name)
        return mark.since if mark is not None and mark.since else self.ctx.moment()

    def say(self, name: str, e: Entry, w: View, since: str, now: float, *, n: int | None = None,
            to: tuple[Via, ...] | None = None) -> list[Out]:
        """Слово `qview` (под замком части): по смене взгляда и новой сессии — без `n`, всем, кому положено по цели;
        ответ на круг — с `n`, только спросившему (`to`). «Не вижу» — сначала обязательство и его запись."""
        if w == "uns":
            e.v.said_no(now)                               # «нет» кандидату — обязательство; срок — в памяти машины
            held = e.v.pledge()
            if held is not None:
                self.disk.pledge_put(name, held)           # та же эпоха не переписывается
        info = e.v.info() if w == "see" else None
        word = QView(l=cast(Side, e.l), g=int(e.g), w=w, since=since[:32], e=e.v.epoch(), t=e.target, i=info, n=n)
        dest: tuple[Via, ...] = to if to is not None else (("server",) if e.target == "r" else ("guest", "server"))
        return [(via, word) for via in dest]

    def out(self, outs: list[Out]) -> None:
        for via, word in outs:
            body = words.encode(word)
            if via == "guest":
                self.parts.guest.send(word.KIND, body)
                continue
            try:
                self._to_server(word, cast("Mapping[str, Json]", body))
            except Exception as e:                        # noqa: BLE001 — отказ канала голосующего не роняет
                log.info("quorum: слово своему серверу не ушло: %s", e)

    def _to_server(self, word: QView | QShare | QTakeOk | QTakeNo, body: Mapping[str, Json]) -> None:
        if isinstance(word, QView):
            self.ctx.channel.send("qview", body)
        elif isinstance(word, QTakeOk):
            self.ctx.channel.send("qtake_ok", body)
        elif isinstance(word, QTakeNo):
            self.ctx.channel.send("qtake_no", body)

    # ── ответы на пробы ──────────────────────────────────────────────────────
    def reply_in(self, name: str, data: bytes) -> None:
        r = Reply.parse(data)
        if r is None:
            return
        outs: list[Out] = []
        shots: list[Shot] = []
        with self.order:
            with self.lock:
                e = self.entries.get(name)
                if e is None:
                    return
                if int(r.e) > e.v.epoch() and not self.disk.sane(int(r.e), self.epochs()):
                    log.warning("quorum: ответ %s несёт эпоху %s далеко впереди известной — эпоха не принята", name,
                                r.e)
                    r = dataclasses.replace(r, e=e.v.epoch())  # ответ — жизнь лидера, эпоха — нет
                now = self.ctx.mono()
                before = e.v.last()
                steps = e.v.reply_in(r, now)
                accepted = e.v.last() is not before
                self._steps(name, e, steps, now, outs, shots)
                if accepted:
                    self.disk.epoch_persist(int(r.e))      # факт догнал поднятую по qtake — та с диска прочь
            self._emit(outs, shots)

    # ── эпоха ────────────────────────────────────────────────────────────────
    def epochs(self) -> list[int]:
        return [e.v.epoch() for e in self.entries.values()]

    def fact(self, e: int) -> None:
        """Эпоха-факт (под замком части): всем голосующим и в запись."""
        if not self.disk.sane(e, self.epochs()):
            log.warning("quorum: эпоха %s далеко впереди известной — не принята", e)
            return
        for ent in self.entries.values():
            ent.v.epoch_in(e)
        self.disk.epoch_persist(e)

    def epoch_in(self, e: int) -> None:
        with self.lock:
            self.fact(int(e))

    def settle(self) -> None:
        """Резерв сказал `state{idle}`: пользователей основы у него нет — эпоха, поднятая по `qtake` без факта, назад
        к факту, и на диске тоже (голосующего ещё может не быть): иначе перезапуск поднял бы её снова."""
        with self.lock:
            for ent in self.entries.values():
                if ent.v.rollback():
                    log.warning("quorum: пользователей основы у резерва нет — эпоха снова %s (поднятую по qtake снял)",
                                ent.v.epoch())
            self.disk.take_unpersist()

    # ── слова кандидата ──────────────────────────────────────────────────────
    def word_in(self, word: QWord, target: Target) -> None:
        cand.word_in(self, word, target)

    # ── чтения ───────────────────────────────────────────────────────────────
    def view_of(self, name: str) -> tuple[View | None, int | None]:
        """Взгляд и эпоха голосующего зонда; голосующего нет — (None, None). Без замка части: снимок серверу монитор
        читает в своей транзакции, а такт голосующего под замком ждёт замка записи базы — взаимное ожидание; чтение
        одного голосующего из словаря и двух его полей целостно и так."""
        e = self.entries.get(name)
        return (e.v.view(), e.v.epoch()) if e is not None else (None, None)

    def own_view(self) -> tuple[str, str]:
        """Свой взгляд зонда на сервер линии и с какого момента; пусто — зонда нет."""
        q = self.ctx.store.quorum()
        if q is None:
            return "", ""
        name = f"awgq{q.l}h"
        mark = self.ctx.store.votes().views.get(name)
        w, _e = self.view_of(name)
        since = mark.since if mark is not None else ""
        if w is not None:
            return str(w), since
        return (mark.w if mark is not None else ""), since

    def server_seen(self) -> bool:
        return self.own_view()[0] == "see"


__all__ = ["Entry", "Out", "Shot", "Via", "Voters"]
