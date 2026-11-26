"""Мир трёх машин кворума: лидер «a», кандидат «b» со своим голосующим, шлюзы — над подставной сетью.

Машины — заводскими функциями договора (`api.leader`, `api.candidate`, `api.voter`); потребители написаны по
докстрокам протоколов: голосующий шлёт пробы и отвечает кандидату словами, лидер отвечает на пробы и ограждается
тактом, кандидат ведёт круги опроса, запись решения и подтверждение. «Диск» участника переживает его перезапуск,
память машины — нет.

Свойства мир сверяет сам, на каждом событии, по истинному времени: лидер пишет и кандидат забрал разом —
`TwoWriters`; к моменту решения лидер не пишет меньше `MARGIN_S` подряд — `NoMargin`. «Лидер пишет» — жив, эпоху
держит сам (не следует за принятой чужой) и не ограждён; «кандидат забрал» — от шага `Take` до снятия решения, а
после запуска открытия (`launch` секунд после `Take`) — насовсем: ни шаг `Rel` машины, ни перезапуск кандидата
решения уже не снимают, слов `qrel` и `state{idle}` узлам нет.

Принятая эпоха. Проба с эпохой больше своей — лидер следует (эпоха пробы, право записи у второй стороны) и просит
слово второго сервера (`qstate`). Кворум «да» под принятой эпохой права записи не возвращает. Возвращает его слово
кандидата: решения и приёма у него нет — он пишет себе на диск эпоху линии больше названной лидером и больше всех
известных ему, поднимает до неё своего голосующего и называет её лидеру; лидер берёт названную эпоху держателем с
ограждением кворума, дальше — обычное правило возврата. Номер эпохи лидера кандидат знает раньше лидера — и называет
его шлюзам в каждом круге опроса (эпоха по фактам: при записанном решении — эпоха решения, а не поднятая своим
«забираю»); шлюз, знающий меньшую, принимает её фактом раньше ответа — его «нет» ложится обязательством под ней.

`rule` — потребитель-нарушитель для проверки самого мира: `old` — прежние правила голосов (последний ответ шлюза
подставляется свежим на каждый круг, подтверждение — без шлюза); `lead_b` — лидер считает только по предложенному
составу сразу; `cand_b` — состав переключается одним шагом: кандидат на предложенный по `qmem`, лидер до `qmem_ok`
считает только по действующему; `selfpass` — принявший чужую эпоху лидер возвращает право записи сам: кворум «да»
под принятой эпохой и слово кандидата «решения и приёма нет» — эпоха + 1 своим счётом, кандидат о ней не знает;
`ask_bare` — круг опроса эпохи не несёт: лидер, умерший с названной ему эпохой, оставляет шлюзы под прежней.
"""
from __future__ import annotations

from typing import Any, cast

from awgbot.agent.quorum import api
from awgbot.agent.quorum.model import (Adopt, Ask, Confirm, Ensemble, ProbeDue, Rel, Take, Tie, Unpledged, Viewed)
from awgbot.agent.wire.quorum.probe import Probe, Reply, View
from awgbot.agent.wire.quorum.words import TakeWhy
from tests5.reserve.quorum import _make as M
from tests5.reserve.quorum._world_net import Chan, Net, NoMargin, TwoWriters, Word

MARGIN_S = 14.0
AFTER_TAKE_S = 120.0

__all__ = ["AFTER_TAKE_S", "MARGIN_S", "NoMargin", "TwoWriters", "World"]


class World(Net):
    def __init__(self, seed: int, v: int = 3, *, extra: tuple[str, ...] = (), rule: str = "now", heal: bool = False,
                 lead_beat_only: bool = False, launch: float | None = None, **kw: Any) -> None:
        self.gws = tuple(f"a{i}" for i in range(1, v))
        self.all_gws = self.gws + tuple(extra)            # шлюзы обоих составов пробуют лидера с начала прогона
        super().__init__(seed, ("a", "b") + self.all_gws, M.T, beat_only=("L",) if lead_beat_only else (), **kw)
        self.rule = rule
        self.heal = heal                                  # сеть полностью чинится сразу после решения
        first = Ensemble(M.G, ("b",) + self.gws)
        self.disk: dict[str, dict[str, Any]] = {g: {"e": M.EPOCH} for g in self.all_gws}
        self.disk["a"] = {"e": M.EPOCH, "act": first, "prop": None}
        self.disk["b"] = {"e": M.EPOCH, "act": first, "next": None}
        self.ch = {g: Chan() for g in self.all_gws}
        self.ld: api.Leader | None = None
        self.cand: api.Candidate | None = None
        self.vt: dict[str, api.Voter] = {}
        self.launch = launch                              # через сколько после `Take` открытие запущено; None — нет
        self.launched = False                             # открытие запущено: решение не снимается
        self.follow = False                               # лидер следует за принятой эпохой: не писатель
        self.free_at: float | None = None                 # `selfpass`: кандидат после принятия сказал «не несу»
        self.adopts: list[float] = []
        self.returns: list[float] = []                    # лидер снова держатель эпохи
        self.writes = False
        self.idle_since = 0.0                             # с какого момента лидер непрерывно не пишет
        self.took = False
        self.takes: list[float] = []
        self.margins: list[float] = []
        self.confirms: list[float] = []                   # все шаги `Confirm`
        self.firsts: list[float] = []                     # первый `Confirm` каждого решения
        self.rels: list[float] = []
        self.marks: list[float] = []                      # отправленные отметки удержания
        self.fences: list[float] = []
        self.unfences: list[float] = []
        self.pair = True
        self.pair_gen = 0
        self.pair_break: int | None = None
        self._own: str | None = None
        self._last: dict[str, View] = {}
        self.start_leader()
        self.start_cand()
        for g in self.all_gws:
            self.start_gw(g)
        self.at(self.tm.tick_s, self._pair_retry)

    # ── лидер ───────────────────────────────────────────────────────────────
    def start_leader(self) -> None:
        if self.alive["a"]:
            return
        d = self.disk["a"]
        self.ld = api.leader("a", d["e"], self.tm)
        self.ld.set_members(d["act"], d["prop"], self.loc("a"))
        self.follow = bool(d.get("follow"))
        self.boot("a")
        self._lead_after()
        self._pair_sync()

    def kill_leader(self) -> None:
        self.alive["a"] = False
        self.ld = None
        self.disarm("L")
        self._lead_state()

    def _lead_state(self) -> None:
        w = self.alive["a"] and not self.follow and self.ld is not None and not self.ld.fenced()
        if w != self.writes:
            self.writes = w
            self.note("a", "пишет" if w else "не пишет")
            if not w:
                self.idle_since = self.t

    def _lead_after(self, ticked: bool = False) -> None:
        self._lead_state()
        self.arm("L", "a", self.ld, ticked=ticked)

    def _lead_tick(self) -> None:
        if self.ld is None:
            return
        step = self.ld.tick(self.loc("a"))
        if step == "unfence" and self.follow:
            if self.rule == "selfpass" and self.free_at is not None:
                self._back(self.disk["a"]["e"] + 1, fenced=False)
            else:                                         # кворум «да» под принятой эпохой: жду слова второго сервера
                self.ld.fence_now(self.loc("a"))
                step = "hold"
        if step != "hold":
            self.note("a", step)
            (self.fences if step == "fence" else self.unfences).append(self.t)
        self._lead_after(ticked=True)

    def _probe_in(self, p: Probe) -> None:
        if self.ld is None:
            return
        now = self.loc("a")
        verdict = self.ld.probe_in(p, now)
        self.note("a", "проба", (p.n, p.w, p.e, int(p.h), verdict))
        if verdict == "ignore":
            return
        if verdict == "adopt":
            d = self.disk["a"]
            d["e"], d["follow"] = p.e, True
            self.follow, self.free_at = True, None
            self.ld.set_epoch(p.e)
            self.ld.fence_now(now)
            self.adopts.append(self.t)
            self.note("a", "эпоха принята", p.e)
            self._pair_sync()
        r = self.ld.reply_for(p, now)
        self.dgram(p.n, "in", self._reply_in, p.n, self.gen[p.n], r)
        self._lead_after()

    def _back(self, e: int, *, fenced: bool) -> None:
        """Лидер — держатель под эпохой `e`: по слову кандидата — с ограждением кворума (право записи вернёт обычное
        правило); `selfpass` — сразу с правом записи, как прежнее тело."""
        if self.ld is None:
            return
        d = self.disk["a"]
        d["e"], d["follow"] = e, False
        self.follow = False
        self.ld.set_epoch(e)
        if fenced:
            self.ld.fence_now(self.loc("a"))
        self.returns.append(self.t)
        self.note("a", "эпоха здесь", e)
        self._lead_after()

    # ── голосующие ──────────────────────────────────────────────────────────
    def _voter(self, node: str) -> api.Voter:
        vt = api.voter("a", node, self.tm)
        vt.start(self.loc(node))
        vt.epoch_in(self.disk[node]["e"])
        self.vt[node] = vt
        return vt

    def start_gw(self, node: str) -> None:
        if self.alive[node]:
            return
        d = self.disk[node]
        self.boot(node)
        vt = self._voter(node)
        if "e_take" in d:
            vt.raise_to(d["e_take"])
        if "pledge" in d:
            vt.pledge_restore(d["pledge"], self.loc(node))
        self.open(node)
        self._after_voter(node)

    def kill_gw(self, node: str) -> None:
        self.alive[node] = False
        self.vt.pop(node, None)
        self.disarm("V" + node)
        self.close(node)

    def _after_voter(self, node: str, ticked: bool = False) -> None:
        if node not in self.vt:
            return
        if node == "b":
            self._sync_own()
        self.arm("V" + node, node, self.vt[node], ticked=ticked)

    def _sync_own(self) -> None:
        if self.cand is None or "b" not in self.vt:
            return
        w = self.vt["b"].view()
        if w != self._own:
            self._own = w
            self.cand.set_own(w, self.loc("b"))
            self._cand_arm()

    def _send_probe(self, node: str) -> None:
        vt, now = self.vt[node], self.loc(node)
        s = vt.probe_out(now, self.tm.probe_s * self.rng.uniform(0.6, 1.4))
        h = False
        if node == "b" and self.cand is not None and vt.probe_view() == "see" and self.cand.holding(now):
            self.cand.held_sent(now)                      # отправленная отметка считается дошедшей
            self.marks.append(self.t)
            h = True
        p = Probe("a", M.G, node, vt.epoch(), vt.probe_view(), s, h)
        if self.sock.get(node, 0) > 0:
            self.sock[node] -= 1
            vt.unsent(s, now)
            return
        self.note(node, "шлёт пробу", (p.w, p.e, int(h)))
        self.dgram(node, "out", self._probe_in, p)

    def _reply_in(self, node: str, gen: int, r: Reply) -> None:
        if self.alive[node] and gen == self.gen[node] and node in self.vt:
            self._v_steps(node, self.vt[node].reply_in(r, self.loc(node)))

    def _v_steps(self, node: str, steps: tuple[object, ...], ticked: bool = False) -> None:
        vt, d = self.vt[node], self.disk[node]
        for s in steps:
            if isinstance(s, ProbeDue):
                self._send_probe(node)
            elif isinstance(s, Adopt):
                vt.epoch_in(s.epoch)
                d["e"] = s.epoch
                self.note(node, "эпоха", s.epoch)
            elif isinstance(s, Viewed):
                self.note(node, "взгляд", s.view)
                if node != "b":
                    self._say_view(node, s.view, None)
            elif isinstance(s, Unpledged):
                d.pop("pledge", None)
        self._after_voter(node, ticked)

    def _say_view(self, node: str, w: View, n: int | None) -> None:
        """`qview` шлюза — по смене взгляда (`n` нет) или ответом на круг; «нет» — обязательство, и оно на диске
        раньше, чем слово ушло."""
        if not self.ch[node].g_alive:
            return
        if w == "uns":
            vt = self.vt[node]
            vt.said_no(self.loc(node))
            e = vt.pledge()
            if e is not None:
                self.disk[node]["pledge"] = e
        self.word(node, "up", ("qview", w, n))

    def _gw_word(self, node: str, w: Word) -> None:
        if node not in self.vt:
            return
        vt, d, now = self.vt[node], self.disk[node], self.loc(node)
        if w[0] == "idle":
            vt.rollback()
            d.pop("e_take", None)
        elif w[0] == "qask":
            if w[2] > d["e"]:                             # эпоха круга — факт: на диск и раньше ответа
                d["e"] = w[2]
                self.note(node, "эпоха из опроса", w[2])
            if w[2]:
                vt.epoch_in(w[2])
            self._say_view(node, vt.view(), w[1])
        elif w[0] == "qtake":
            ans = vt.take(w[1], "vote", now)
            if ans == "ok":
                d["e_take"] = w[1] + 1                    # сначала диск, потом слово
                self.word(node, "up", ("qtake_ok", w[1], w[2]))
            else:
                self.word(node, "up", ("qtake_no", w[1], w[2], ans))
        elif w[0] == "qrel":
            vt.release(w[1])
            d.pop("e_take", None)
        self._after_voter(node)

    # ── каналы слов ─────────────────────────────────────────────────────────
    def open(self, node: str) -> None:
        """Новое соединение шлюза с кандидатом; первые слова — `state{idle}` кандидата без записи решения и
        `qview` шлюза."""
        if self.cand is None or node not in self.vt:
            return
        ch = self.ch[node]
        if ch.c_alive or ch.g_alive:
            self.close(node)
        ch.gen += 1
        ch.c_alive = ch.g_alive = ch.up = ch.down = True
        self.cand.channel(node, True, self.loc("b"))
        if "dec" not in self.disk["b"]:
            self.word(node, "down", ("idle",))
        self._say_view(node, self.vt[node].view(), None)
        self._cand_arm()
        self._after_voter(node)

    def close(self, node: str) -> None:
        ch = self.ch[node]
        was = ch.c_alive
        ch.gen += 1
        ch.c_alive = ch.g_alive = ch.up = ch.down = False
        self.unhold(node)
        if was and self.cand is not None:
            self.cand.channel(node, False, self.loc("b"))
            self._cand_arm()

    def half(self, node: str, mode: str) -> None:
        """Полуоткрытый канал: `up` — слова шлюза не доходят, `down` — слова кандидата; `gw` — шлюз знает, что
        канала нет, кандидат считает его живым."""
        ch = self.ch[node]
        if mode == "up":
            ch.up = False
        elif mode == "down":
            ch.down = False
        else:
            ch.g_alive = ch.up = ch.down = False

    def deliver(self, node: str, d: str, w: Word) -> None:
        if d == "down":
            self._gw_word(node, w)
        elif self.cand is not None:
            now = self.loc("b")
            if w[0] == "qview":
                self._last[node] = w[1]
                self.cand.view_in(node, w[1], now, n=w[2])
            elif w[0] == "qtake_ok":
                self.cand.take_ok(node, w[2], now)
            elif w[0] == "qtake_no":
                self.cand.take_no(node, w[2], cast(TakeWhy, w[3]), now)
            self._cand_arm()

    # ── кандидат ────────────────────────────────────────────────────────────
    def start_cand(self) -> None:
        if self.alive["b"]:
            return
        d = self.disk["b"]
        self.boot("b")
        now = self.loc("b")
        self.cand = api.candidate("a", "b", self.tm, self.rng.uniform, now)
        self.cand.set_members(d["act"], d["next"], now)
        self._own = None
        self._last = {}
        self._voter("b")
        # решение прежнего процесса снято: запись прочь, узлам `qrel`; открытие запущено — решение в силе
        dec = None if self.launched else d.pop("dec", None)
        self.took = self.launched
        if self.launched and "dec" in d:
            self.vt["b"].raise_to(d["dec"]["e"] + 1)
        for g in self.all_gws:
            self.open(g)
        if dec is not None:
            for g in sorted(dec["nodes"]):
                self.word(g, "down", ("qrel", dec["e"]))
        self._after_voter("b")
        self._cand_arm()
        self._pair_sync()

    def kill_cand(self) -> None:
        self.alive["b"] = False
        self.cand = None
        self.vt.pop("b", None)
        self.disarm("C")
        self.disarm("Vb")
        for g in self.all_gws:
            self.close(g)

    def _cand_arm(self, ticked: bool = False) -> None:
        self.arm("C", "b", self.cand, ticked=ticked)

    def _cand_tick(self) -> None:
        c = self.cand
        if c is None:
            return
        now, d, own = self.loc("b"), self.disk["b"], self.vt["b"]
        for s in c.tick(now):
            if self.launched and not isinstance(s, Ask):
                continue                                  # открытие запущено: машина решений больше не ведёт
            if isinstance(s, Ask):
                fact = 0 if self.rule == "ask_bare" else d["dec"]["e"] if "dec" in d else own.epoch()
                for g in s.nodes:
                    self.word(g, "down", ("qask", s.n, fact))
                    if self.rule == "old" and g in self._last:
                        c.view_in(g, self._last[g], now, n=s.n)
            elif isinstance(s, Confirm):
                dec = d.get("dec")
                if dec is None:
                    e = own.epoch()
                    dec = d["dec"] = {"e": e, "nodes": set()}
                    own.raise_to(e + 1)
                    self.firsts.append(self.t)
                dec["nodes"] |= set(s.nodes)
                self.confirms.append(self.t)
                for g in s.nodes:
                    self.word(g, "down", ("qtake", dec["e"], s.n))
                    if self.rule == "old":
                        c.take_ok(g, s.n, now)
            elif isinstance(s, Take):
                self._take()
            elif isinstance(s, Rel):
                dec = d.pop("dec", None)
                for g in sorted(set(s.nodes) | (dec["nodes"] if dec else set())):
                    self.word(g, "down", ("qrel", dec["e"] if dec else own.epoch()))
                own.rollback()
                self.took = False
                self.rels.append(self.t)
                self.note("b", "решение снято")
            elif isinstance(s, Tie):
                self.note("b", "ничья", s.over)
        self._after_voter("b")
        self._cand_arm(ticked=self.rule != "old")

    def _take(self) -> None:
        if self.writes:
            raise TwoWriters(self.report("кандидат забрал при пишущем лидере"))
        margin = self.t - self.idle_since
        self.took = True
        self.takes.append(self.t)
        self.margins.append(margin)
        self.note("b", "забрал", round(margin, 2))
        if self.launch is not None:
            self.at(self.t + self.launch, self._launch, len(self.takes))
        if margin < MARGIN_S:
            raise NoMargin(self.report(f"к решению лидер не пишет только {margin:.2f} с"))
        self.end = max(self.end, self.t + AFTER_TAKE_S)
        if self.heal:
            self.at(self.t, self.mend_all)

    def _launch(self, k: int) -> None:
        if self.took and len(self.takes) == k and self.alive["b"] and not self.launched:
            self.launched = True
            self.note("b", "открытие запущено")

    # ── смена состава по каналу пары ────────────────────────────────────────
    def propose(self, voters: tuple[str, ...], brk: int | None = None) -> None:
        """Лидер пишет предложение (поколение + 1). `brk` — на каком шаге рвётся канал пары: 1 — кандидат записал
        `peer_next`, его `qmem_ok` не ушёл; 2 — лидер получил `qmem_ok`, его слово о действующем составе не ушло."""
        d = self.disk["a"]
        if self.ld is None or d["prop"] is not None:
            return
        prop = d["prop"] = Ensemble(d["act"].g + 1, tuple(voters))
        self.pair_break = brk
        if self.rule == "lead_b":
            self.ld.set_members(prop, None, self.loc("a"))
        elif self.rule != "cand_b":
            self.ld.set_members(d["act"], prop, self.loc("a"))
        self._lead_after()
        self._pair_sync()

    def pair_cut(self) -> None:
        self.pair = False
        self.pair_gen += 1

    def pair_mend(self) -> None:
        self.pair = True
        self._pair_sync()

    def _pair_retry(self) -> None:
        self._pair_sync()
        self.at(self.t + self.tm.tick_s, self._pair_retry)

    def _pair_say(self, to: str, w: Word) -> None:
        if self.pair:
            self.at(self.t + self.rng.uniform(0.0, 0.5), self._pair_in, to, self.pair_gen, w)

    def _pair_sync(self) -> None:
        """Каждая сторона повторяет слово своего шага: канал пары мог рваться, сторона — перезапускаться."""
        a, b = self.disk["a"], self.disk["b"]
        if self.alive["a"]:
            self._pair_say("b", ("qmem", a["prop"]) if a["prop"] is not None else ("st", a["act"]))
            if a.get("follow"):
                self._pair_say("b", ("qstate", a["e"]))
        if self.alive["b"] and b["next"] is not None:
            self._pair_say("a", ("qmem_ok", b["next"].g))

    def _pair_in(self, to: str, gen: int, w: Word) -> None:
        if gen != self.pair_gen or not self.pair:
            return
        if to == "b" and self.cand is not None:
            d, now = self.disk["b"], self.loc("b")
            if w[0] == "qmem" and w[1].g > d["act"].g:
                if d["next"] != w[1]:
                    d["next"] = w[1]
                    self.note("b", "peer_next", w[1].g)
                    if self.rule == "cand_b":
                        self.cand.set_members(w[1], None, now)
                    else:
                        self.cand.set_members(d["act"], w[1], now)
                    self._cand_arm()
                    if self.pair_break == 1:
                        self.pair_cut()
                self._pair_say("a", ("qmem_ok", w[1].g))
            elif w[0] == "st" and w[1].g > d["act"].g:
                d["act"], d["next"] = w[1], None
                self.note("b", "состав", w[1].g)
                self.cand.set_members(w[1], None, now)
                self._cand_arm()
            elif w[0] == "qstate" and "dec" not in d and not self.took:
                if self.rule == "selfpass":
                    self._pair_say("a", ("free", w[1]))
                else:
                    d["e"] = max(d["e"], w[1] + 1)        # на диск раньше слова; голосующий — не ниже записи
                    self.vt["b"].epoch_in(d["e"])
                    self.note("b", "эпоху отдаю", d["e"])
                    self._after_voter("b")
                    self._pair_say("a", ("grant", d["e"]))
        elif to == "a" and self.ld is not None:
            d = self.disk["a"]
            if w[0] == "qmem_ok" and d["prop"] is not None and d["prop"].g == w[1]:
                d["act"], d["prop"] = d["prop"], None
                self.note("a", "состав", w[1])
                self.ld.set_members(d["act"], None, self.loc("a"))
                self._lead_after()
                if self.pair_break == 2:
                    self.pair_cut()
                self._pair_say("b", ("st", d["act"]))
            elif w[0] == "grant" and w[1] > d["e"]:
                self._back(w[1], fenced=self.follow)      # держатель и так — эпоха поднята до названной, роль та же
            elif w[0] == "free" and self.follow:
                self.free_at = self.t

    # ── расписание отказов ──────────────────────────────────────────────────
    def cut_link(self, node: str, d: str = "both") -> None:
        self.cut |= {(node, x) for x in (("out", "in") if d == "both" else (d,))}

    def mend_link(self, node: str, d: str = "both") -> None:
        self.cut -= {(node, x) for x in (("out", "in") if d == "both" else (d,))}

    def set_loss(self, p: float) -> None:
        self.loss = p

    def sock_fail(self, node: str, k: int) -> None:
        self.sock[node] = k

    def mend_all(self) -> None:
        self.cut.clear()
        self.loss = 0.0
        self.sock.clear()
        if not self.pair:
            self.pair_mend()
        for g in self.all_gws:
            if not self.ch[g].whole:                      # целый канал не трогаем: его закрытие само сняло бы голос
                self.open(g)

    # ── что мир даёт основе ─────────────────────────────────────────────────
    def wake(self, key: str) -> None:
        if key == "L":
            self._lead_tick()
        elif key == "C":
            self._cand_tick()
        elif key[1:] in self.vt:
            self._v_steps(key[1:], self.vt[key[1:]].tick(self.loc(key[1:])), ticked=True)

    def tick_all(self, p: str) -> None:
        if p == "a":
            self._lead_tick()
            return
        if p in self.vt:
            self._v_steps(p, self.vt[p].tick(self.loc(p)), ticked=True)
        if p == "b":
            self._cand_tick()

    def check(self) -> None:
        if self.took and self.writes:
            raise TwoWriters(self.report("лидер пишет, а кандидат забрал"))
