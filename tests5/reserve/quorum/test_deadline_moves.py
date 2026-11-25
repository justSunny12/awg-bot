"""Срок после такта (`agent/quorum`, `Leader.deadline`, `Voter.deadline`): после `tick(now)` — у голосующего ещё и
после `probe_out` на шаг `ProbeDue` — ближайший срок строго позже `now` либо его нет.

Цена ошибки: потребитель будит себя к сроку машины (задача приёма ответов шлюза, разовый запуск такта автомата);
срок, оставшийся на `now` после такта, — побудка без ожидания по кругу: процессор занят, а слова и ответы ждут замка.
"""
from __future__ import annotations

import random

import pytest

from awgbot.agent.quorum import model as qm
from tests5.reserve.quorum import _make as M
from tests5.reserve.quorum._make import EPOCH, T, T0

SEEDS = 150
STEPS = 400


def _after(deadline: float | None, now: float, what: str) -> None:
    assert deadline is None or deadline > now, f"{what}: срок {deadline} не позже такта {now}"


@pytest.mark.parametrize("seed", range(SEEDS))
def test_the_voter_deadline_is_later_than_the_tick(seed: int):
    rnd = random.Random(seed)
    vt = M.voter()
    now = T0
    sent: list[int] = []
    for _ in range(STEPS):
        now += rnd.choice((0.0, 0.3, 1.0, 2.9, 3.0, 4.0, 7.0, 16.0, 31.0, 50.0)) * rnd.random()
        roll = rnd.random()
        steps: tuple[object, ...] = ()
        if roll < 0.35 and sent:
            steps = vt.reply_in(M.reply(sent.pop(), EPOCH + (rnd.random() < 0.03)), now)
        elif roll < 0.42:
            vt.said_no(now)
        elif roll < 0.46:
            vt.pause(now, rnd.choice((5.0, 60.0, 400.0)))
        elif roll < 0.50:
            vt.take(vt.epoch(), rnd.choice(("vote", "code")), now)
        elif roll < 0.54:
            vt.release(vt.epoch() - 1)
        elif roll < 0.57:
            vt.restart(now)
        elif roll < 0.60 and sent:
            vt.unsent(sent.pop(), now)
        steps = steps + vt.tick(now)
        if any(isinstance(s, qm.ProbeDue) for s in steps):
            sent.append(vt.probe_out(now, T.probe_s * rnd.uniform(0.6, 1.4)))
        _after(vt.deadline(now), now, f"голосующий, семя {seed}")
        dl = vt.deadline(now)
        if dl is not None and rnd.random() < 0.6:
            now = dl                               # побудка ровно в отданный момент


@pytest.mark.parametrize("seed", range(SEEDS))
def test_the_leader_deadline_is_later_than_the_tick(seed: int):
    rnd = random.Random(seed)
    v = rnd.choice((2, 3, 4))
    ld = M.leader(v)
    nodes = M.voters(v)
    now = T0
    for _ in range(STEPS):
        now += rnd.choice((0.0, 0.5, 3.0, 9.0, 15.0, 27.0, 30.0, 60.0)) * rnd.random()
        roll = rnd.random()
        if roll < 0.55:
            node = rnd.choice(nodes)
            verdict = M.probe(ld, node, rnd.choice(("see", "see", "see", "sus", "uns", "held")), now,
                              e=EPOCH + (rnd.random() < 0.02), h=node == "b" and rnd.random() < 0.3)
            if verdict == "adopt" and rnd.random() < 0.5:
                ld.fence_now(now)
        elif roll < 0.58:
            ld.fence_now(now)
        elif roll < 0.61:
            ld.arm(rnd.random() < 0.5)
        elif roll < 0.64:
            ld.set_members(M.ens(nodes), M.ens(nodes[:-1] + ("a9",), M.G + 1) if rnd.random() < 0.5 else None, now)
        ld.tick(now)
        _after(ld.deadline(now), now, f"лидер, семя {seed}")
        dl = ld.deadline(now)
        if dl is not None and rnd.random() < 0.6:
            now = dl
