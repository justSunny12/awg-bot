"""Сборка машин кворума для тестов: линия «a», лидер «a», кандидат «b», голосующие — «b» и шлюзы a1…a(v−1).

Договор (`agent/quorum/api.py`) называет конструкторы `leader`, `candidate`, `voter`; ансамбли счёта машине даёт
`set_members` (здесь — один действующий; предложенный тест даёт сам); разброс кругов опроса кандидату — функцией
`spread(нижняя, верхняя)` (здесь — постоянная `one`: моменты кругов в тестах точные; где проверяется сам разброс,
тест даёт свою). Сюда собрано то, что тестам нужно сверх договора: стартовые состояния (лидер, уже снявший стартовое
ограждение; голосующий, уже видящий лидера; кандидат с открытыми каналами) и прогон кандидата побудкой по сроку —
вызовами договора, без полей тела.
"""
from __future__ import annotations

import heapq

from awgbot.agent.quorum import api
from awgbot.agent.quorum.model import Ask, Ensemble, Timing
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


def one(lo: float, hi: float) -> float:
    """Разброс без разброса: первый круг — номер 1, интервалы кругов — ровно 4 и 30 с."""
    return 1.0


def candidate(v: int, spread: api.Spread | None = None, *, now: float = 0.0, own: str = "see",
              live: bool = True) -> api.Candidate:
    """Кандидат «b» с действующим ансамблем из v узлов, созданный в `now` (задолго до T0: запрет подтверждения
    после создания вышел); каналы шлюзов открыты, свой взгляд — `own`."""
    c = api.candidate("a", "b", T, spread or one, now)
    c.set_members(ens(voters(v)), None, now)
    if live:
        for n in voters(v)[1:]:
            c.channel(n, True, now)
    c.set_own(own, now)  # type: ignore[arg-type]
    return c


def run(c: api.Candidate, start: float, end: float, says: dict | None = None,
        lag: float = 0.0) -> list[tuple[float, object]]:
    """Машину будят только в моменты `deadline()` и приходом ответов. `says` — чем шлюз отвечает на круг: взгляд
    или функция от момента выдачи круга (`None` — молчит); ответ приходит через `lag` после выдачи."""
    out: list[tuple[float, object]] = []
    mail: list[tuple[float, int, str, str, int]] = []
    now = start
    for _ in range(100_000):
        while mail and mail[0][0] <= now:
            _, _, node, w, n = heapq.heappop(mail)
            c.view_in(node, w, now, n=n)  # type: ignore[arg-type]
        steps = c.tick(now)
        after = c.deadline(now)
        assert after is None or after > now, f"срок не сдвинулся после побудки в {now - T0}"
        for s in steps:
            out.append((now, s))
            if isinstance(s, Ask) and says:
                for node in s.nodes:
                    w = says.get(node)
                    w = w(now) if callable(w) else w
                    if w is not None:
                        heapq.heappush(mail, (now + lag, len(out), node, w, s.n))
        if mail and mail[0][0] <= now:
            continue
        nxt = min((x for x in (c.deadline(now), mail[0][0] if mail else None) if x is not None), default=None)
        if nxt is None or nxt > end:
            return out
        now = max(now, nxt)
    raise AssertionError("побудка по сроку не кончается")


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
