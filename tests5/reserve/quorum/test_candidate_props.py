"""Машина кандидата (`agent/quorum`, `candidate()`): правила решения и ближайший срок на случайных расписаниях.

Цена ошибки — та же, что у подтверждения, но в сочетаниях, которых именованный тест не перебирает: ответ не по
порядку и за сроком голоса, обрыв канала посреди подтверждения, смена ансамблей и своего взгляда, сброс и отказ
между кругами. Годность голосов и окна здесь считает свой счёт теста — по определению договора, а не чтениями
машины.
"""
from __future__ import annotations

import copy
import heapq
import random

import pytest

from awgbot.agent.quorum import api
from awgbot.agent.quorum import model as qm
from tests5.reserve.quorum import _make as M
from tests5.reserve.quorum._make import G, T, T0

V, UP, HOLD = T.vote_s, T.up_s, T.hold_s


class _Oracle:
    """Годность голосов и окна по определению договора — своим счётом, без чтений машины."""

    def __init__(self, created):
        self.created, self.held, self.own, self.own_win = created, None, "see", None
        self.ens, self.rounds, self.node, self.dec = (), {}, {}, None

    def gws(self):
        return {n for e in self.ens for n in e.voters if n != "b"}

    def advance(self, now):
        for st in self.node.values():
            if st["until"] is not None and now >= st["until"]:
                st["until"] = st["win"] = None

    def members(self, ens):
        self.ens = ens
        self.node = {n: st for n, st in self.node.items() if n in self.gws()}
        if self.dec is not None:
            self.dec["N"] &= self.gws()
            self.dec["ok"] &= self.gws()

    def own_set(self, w, now):
        w = "see" if w == "held" else w
        if w != self.own:
            self.own, self.own_win = w, now if w == "uns" else None

    def word(self, node, w, now, n):
        if node not in self.gws():
            return
        st = self.node.setdefault(node, {"n": None, "until": None, "win": None})
        if n is None:
            if w != "uns":
                st["until"] = st["win"] = None
            return
        at, nodes = self.rounds.get(n, (None, ()))
        if at is None or node not in nodes or now >= at + V or (st["n"] is not None and n < st["n"]):
            return
        st["n"], st["until"] = n, at + V
        st["win"] = (now if st["win"] is None else st["win"]) if w == "uns" else None

    def unvote(self, node):
        if node in self.node:
            self.node[node]["until"] = self.node[node]["win"] = None

    def answer(self, node, n, why=None):
        d = self.dec
        if d is None or node not in d["N"] or n not in d["nums"]:
            return
        if why is None:
            d["ok"].add(node)
            return
        d["N"].discard(node)
        d["ok"].discard(node)
        if why != "epoch":
            self.unvote(node)

    def reset(self, now):
        self.node, self.dec = {}, None
        self.own_win = now if self.own == "uns" else None

    def ripe(self, node, now):
        win = self.own_win if node == "b" else self.node.get(node, {}).get("win")
        return win is not None and now >= win + UP

    def most(self, pred):
        return bool(self.ens) and all(2 * sum(1 for n in e.voters if pred(n)) > e.v for e in self.ens)

    def check(self, steps, now):
        """Шаги одного такта против своего счёта; ответ — (первых подтверждений, решений)."""
        firsts = takes = 0
        for i, s in enumerate(steps):
            if isinstance(s, qm.Ask):
                self.rounds[s.n] = (now, set(s.nodes))
            elif isinstance(s, qm.Confirm):
                assert i and steps[i - 1] == qm.Ask(steps[i - 1].nodes, s.n), f"подтверждение без своего круга: {steps}"
                if self.dec is None:
                    assert s.nodes and all(self.ripe(n, now) for n in s.nodes), f"незрелое окно в N: {s}"
                    assert self.most(lambda n: n in s.nodes or (n == "b" and self.ripe("b", now))), f"нет большинства: {s}"
                    assert now >= self.created + HOLD and (self.held is None or now >= self.held + HOLD), "запрет не вышел"
                    self.dec = {"nums": set(), "N": set(s.nodes), "ok": set(), "taken": False}
                    firsts += 1
                else:
                    assert not self.dec["taken"] and set(s.nodes) <= self.dec["N"] - self.dec["ok"], f"повтор не тем: {s}"
                self.dec["nums"].add(s.n)
            elif isinstance(s, qm.Take):
                assert self.dec is not None and not self.dec["taken"] and set(s.nodes) <= self.dec["ok"], f"не из ответов: {s}"
                assert self.most(lambda n: n in s.nodes or (n == "b" and self.ripe("b", now))), f"нет большинства: {s}"
                self.dec["taken"] = True
                takes += 1
            elif isinstance(s, qm.Rel):
                assert self.dec is not None, "снятие без решения"
                self.dec = None
        return firsts, takes


def _random_run(seed):
    """Случайное расписание: лидер пропадает и возвращается, шлюзы отвечают с задержкой и потерями, каналы рвутся,
    состав меняется; машину будят и по сроку, и в случайные моменты. Ответ — (первых подтверждений, решений)."""
    rnd = random.Random(seed)
    act = M.ens(M.voters(rnd.randint(2, 5)))
    alt = M.ens(("b",) + tuple(rnd.sample(["a1", "a2", "a3", "a4", "a5", "a6"], rnd.randint(1, 4))), G + 1)
    pool = sorted(set(act.voters + alt.voters) - {"b"})
    two = rnd.random() < 0.4
    now = T0
    created = now - rnd.choice([0, 20, 200])
    c = api.candidate("a", "b", T, random.Random(seed + 1).uniform, created)
    o = _Oracle(created)

    def members():
        c.set_members(act, alt if two else None, now)
        o.members((act, alt) if two else (act,))

    members()
    up = {n for n in pool if rnd.random() < 0.9}
    for n in sorted(up):
        c.channel(n, True, now)
    c.set_own("see", now)
    view = {n: "see" for n in pool}
    down, flip_at = False, now + rnd.uniform(0, 60)
    mail, seq, firsts, takes = [], 0, 0, 0
    while now < T0 + 700:
        o.advance(now)
        while mail and mail[0][0] <= now:
            _, _, kind, node, n, w = heapq.heappop(mail)
            if node not in up:
                continue
            if kind == "view":
                c.view_in(node, w, now, n=n)
                o.word(node, w, now, n)
            elif kind == "ok":
                c.take_ok(node, n, now)
                o.answer(node, n)
            else:
                c.take_no(node, n, w, now)
                o.answer(node, n, w)
        if now >= flip_at:                               # лидер пропал или вернулся: взгляды идут за ним не у всех
            down = not down
            flip_at = now + (rnd.uniform(80, 250) if down else rnd.uniform(20, 120))
            if rnd.random() < 0.85:
                c.set_own("uns" if down else "see", now)
                o.own_set("uns" if down else "see", now)
            for n in pool:
                if rnd.random() < 0.85:
                    view[n] = "uns" if down else "see"
                    if n in up and rnd.random() < 0.8:
                        c.view_in(n, view[n], now)
                        o.word(n, view[n], now, None)
        r = rnd.random() * 5                             # помехи редки: окну нужно 55 с подряд, а ходов — два в секунду
        if r < 0.01:
            n = rnd.choice(pool)
            if n in up:                                  # сессия закрыта: её ответы в пути пропали
                up.discard(n)
                c.channel(n, False, now)
                o.node.pop(n, None)
                mail = [m for m in mail if m[3] != n]
                heapq.heapify(mail)
            else:
                up.add(n)
                c.channel(n, True, now)
        elif r < 0.02:
            w = rnd.choice(["see", "sus", "uns", "held"])
            c.set_own(w, now)
            o.own_set(w, now)
        elif r < 0.03:
            two = not two
            members()
        elif r < 0.035:
            c.reset(now)
            o.reset(now)
        elif r < 0.045 and o.dec is not None:
            c.drop(now)
            o.dec = None
        if c.holding(now) and rnd.random() < 0.3:
            c.held_sent(now)
            o.held = now
        steps = c.tick(now)
        a, b = o.check(steps, now)
        firsts, takes = firsts + a, takes + b
        for s in steps:
            if isinstance(s, qm.Ask):
                for n in s.nodes:
                    if rnd.random() < 0.9:               # ответ теряется, опаздывает за срок голоса, приходит не по порядку
                        seq += 1
                        w = view[n] if rnd.random() < 0.98 else "sus"
                        lag = rnd.choice([0.05, 0.05, 0.3, 0.3, 1, 1, 3, 9, 16])
                        heapq.heappush(mail, (now + lag, seq, "view", n, s.n, w))
            elif isinstance(s, qm.Confirm):
                for n in s.nodes:
                    r, seq = rnd.random(), seq + 1
                    at = now + rnd.choice([0.05, 0.5, 2])
                    if r < 0.75:                         # иногда — с номером прежнего подтверждения
                        k = s.n if rnd.random() < 0.9 else s.n - rnd.randint(1, 6)
                        heapq.heappush(mail, (at, seq, "ok", n, k, None))
                    elif r < 0.9:
                        heapq.heappush(mail, (at, seq, "no", n, s.n, rnd.choice(["seen", "lapsed", "epoch"])))
        d = c.deadline(now)
        assert d is None or d > now, f"после такта в {now - T0} срок не позже него: {d}"
        if rnd.random() < 0.3:
            t = rnd.uniform(now, d if d is not None else now + 60)
            if d is None or t < d:
                assert copy.deepcopy(c).tick(t) == (), f"шаг до срока {d}: такт в {t - T0}"
        nxt = [now + rnd.uniform(0.1, 6)]
        if d is not None and rnd.random() < 0.8:
            nxt.append(d)
        if mail:
            nxt.append(mail[0][0])
        now = max(now, min(nxt))
    return firsts, takes


@pytest.mark.parametrize("seed", range(60))
def test_random_schedules_keep_the_rules_of_the_decision_and_the_deadline_honest(seed):
    """В каждом первом `Confirm` у каждого узла N «нет» годно непрерывно не меньше окна, N со своим зрелым голосом
    — большинство в каждом ансамбле, запрет после отметки и создания вышел; `Take` — только из ответов на `Confirm`
    этого решения и при большинстве; до названного срока такт шагов не даёт, после такта срок строго позже."""
    _random_run(seed)


def test_the_random_schedules_do_confirm_and_decide():
    runs = [_random_run(seed) for seed in range(60, 80)]
    assert sum(a for a, _ in runs) > 10 and sum(b for _, b in runs) > 5, f"расписания до решений не доходят: {runs}"
