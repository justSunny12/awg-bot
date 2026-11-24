"""Сборка машин кворума для тестов: линия «a», лидер «a», кандидат «b», голосующие — «b» и шлюзы a1…a(v−1).

Договор (`agent/quorum/api.py`) называет конструкторы `leader`, `candidate`, `voter`; ансамбли счёта машине даёт
`set_members` (здесь — один действующий; предложенный тест даёт сам); разброс повтора опроса кандидату — функцией
`spread(нижняя, верхняя)` (здесь — свой `random.Random` с семенем: прогон повторяем). Сюда собрано то, что тестам нужно сверх договора: стартовые
состояния (лидер, уже снявший стартовое ограждение; голосующий, уже видящий лидера) — вызовами договора, без полей
тела.
"""
from __future__ import annotations

import random

from awgbot.agent.quorum import api
from awgbot.agent.quorum.model import Ensemble, Timing
from awgbot.agent.wire.quorum.probe import Probe, Reply

T = Timing()
EPOCH = 12
G = 4
T0 = 1000.0


def voters(v: int) -> tuple[str, ...]:
    return ("b",) + tuple(f"a{i}" for i in range(1, v))


def ens(nodes: tuple[str, ...], g: int = G) -> Ensemble:
    return Ensemble(g, tuple(nodes))


def leader(v: int, *, epoch: int = EPOCH, g: int = G, now: float = 0.0, timing: Timing = T) -> api.Leader:
    ld = api.leader("a", epoch, timing)
    ld.set_members(ens(voters(v), g), None, now)
    return ld


def probe(ld: api.Leader, node: str, w: str, now: float, *, e: int = EPOCH, g: int = G, s: int = 1,
          h: bool = False) -> str:
    return ld.probe_in(Probe("a", g, node, e, w, s, h), now)  # type: ignore[arg-type]


def leading(v: int, at: float = T0) -> api.Leader:
    """Лидер, снявший стартовое ограждение первым кворумом: все видят в `at` — «да» в окне до `at` + W."""
    ld = leader(v)
    for n in voters(v):
        probe(ld, n, "see", at)
    assert ld.tick(at) == "unfence" and not ld.fenced(), "подготовка: старт не снял ограждение"
    return ld


def candidate(v: int, spread: api.Spread | None = None) -> api.Candidate:
    c = api.candidate("a", v, "b", T, spread or random.Random(v).uniform)
    c.set_members(voters(v), v)
    return c


def run(c: api.Candidate, start: float, end: float, step: float = 1.0) -> list[tuple[float, object]]:
    out, now = [], start
    while now <= end:
        out += [(now, s) for s in c.tick(now)]
        now += step
    return out


def reply(s: int, e: int = EPOCH, r: str = "lead") -> Reply:
    return Reply("a", G, e, r, s, 2, 3)  # type: ignore[arg-type]


def voter() -> api.Voter:
    vt = api.voter("a", "a1", T)
    vt.start(T0)
    vt.epoch_in(EPOCH)
    return vt


def answered(vt: api.Voter, now: float, e: int = EPOCH) -> tuple[object, ...]:
    s = vt.probe_out(now, T.probe_s)
    return vt.reply_in(reply(s, e), now + 0.1)


def seeing() -> api.Voter:
    """Голосующий, видящий лидера: последний ответ — в T0 + 15,1, плановая проба — в T0 + 30."""
    vt = voter()
    answered(vt, T0)
    answered(vt, T0 + 4)
    assert vt.view() == "see", "подготовка: два ответа не дали «вижу»"
    answered(vt, T0 + 15)                          # проба, которую «вижу» просит сразу, — уже с `see`
    return vt
