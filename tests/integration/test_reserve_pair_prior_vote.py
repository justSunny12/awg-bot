"""Голос этого сервера за линию второго сервера, оставшегося на 4.2.0 (без новой формы
канала пары): голосования между ними нет, а свои пробы её линии остаются.

Этот сервер — «Alpha», сторона линии `a` (tests/integration/_reserve_quorum_common); второй —
«Beta» на 4.2.0, его линия `b` с двумя шлюзами (голосующих у неё три: этот сервер и шлюзы,
порог — два). Конфиг зонда к её AWG лежит с прежнего обмена (`qprobe` до обновления), поколение
и порт её ответчика — из её `st.quo`. Что ответчик 4.2.0 сделает с этими пробами — решает его
код (tests/priorkit.py: настоящий метод приёма пробы и машина лидера тега).

Цена ошибки: без этих проб сервер 4.2.0 держит большинство, только пока его видят оба шлюза:
один перезагрузился — его бот в ограждении, пользователям отказ, пока шлюз не вернётся; проба
с чужой эпохой — сервер 4.2.0 принял бы её и ушёл в следование; слова кворума ей — их она не
прочтёт.
"""
from __future__ import annotations

import pytest

from awgbot.common import pairid1, probenet
from awgbot.util import wgkeys
from awgbot.util.quorum.probe import Info, Probe, Reply
from tests import priorkit
from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm
from tests.integration import _reserve_quorum_common as qc

pytestmark = pytest.mark.integration
rsv = rc.rsv
quo = qc.quo

PRIOR = list(pairid1.CAPS_PRIOR) + list(pairid1.JOURNAL_CAPS_PRIOR)    # сервер 4.2.0
LINE = {"l": "b", "g": 3, "members": ["b", "a", "b1", "b2"], "active": True, "why": [], "port": 8789}
EPOCH = 7                                                             # эпоха линии `b` у сервера 4.2.0
NAME = "awgqbh"                                                       # мой зонд к её AWG


@pytest.fixture(scope="module")
def prior(tmp_path_factory) -> priorkit.PriorPair:
    return priorkit.prior_or_skip(tmp_path_factory)


def _conf() -> str:
    """Конфиг зонда, который основа линии `b` прислала до обновления этого сервера."""
    priv, _ = wgkeys.keypair()
    return (f"[Interface]\nAddress = {probenet.node_addr('b', 'a')}/32\nPrivateKey = {priv}\n\n[Peer]\n"
            f"PublicKey = {wgkeys.keypair()[1]}\nPresharedKey = {wgkeys.psk()}\n"
            f"AllowedIPs = {probenet.responder_addr('b')}/32\nEndpoint = {qc.PEER_IP}:45001\n")


@pytest.fixture()
def mixed(quo):
    quo.rsv_put("rsv_probes", {"mine": {NAME: {"conf": _conf(), "g": LINE["g"], "at": "2026-11-01T10:00:00+03:00"}}})
    rm.st_in(quo, version="4.2.0", caps=PRIOR, quo=dict(LINE))
    assert quo.reserve_peer_below_floor(), "условие теста: вторая сторона без новой формы"
    return quo


def _run(s, probes: int) -> tuple[list[tuple], list[tuple[bytes, str]], list[Probe]]:
    """Такты кворума, пока не уйдёт `probes` проб; на каждую — ответ ответчика её линии."""
    acts: list[tuple] = []
    sent: list[tuple[bytes, str]] = []
    parsed: list[Probe] = []
    src = s.reserve_quorum_probe_ifaces()[NAME]["node_addr"]
    for _ in range(400):
        got = s.quorum_tick()
        acts += got
        for a in got:
            if a[0] == "probe" and a[1] == NAME:
                p = Probe.parse(a[2])
                sent.append((a[2], src))
                parsed.append(p)
                r = Reply(p.l, p.g, EPOCH, "lead", p.s, 2, 3, Info())
                acts += s.quorum_reply_in(NAME, r.encode())
        if len(sent) >= probes:
            return acts, sent, parsed
        s.clock.t += 1
    raise AssertionError(f"за 400 с ушло проб: {len(sent)}")


def test_the_tick_keeps_probing_the_line_of_the_prior_release(mixed):
    acts, _sent, parsed = _run(mixed, 3)
    assert [(p.l, p.g, p.n) for p in parsed] == [("b", 3, "a")] * 3, parsed
    assert parsed[-1].w == "see" and parsed[-1].e == EPOCH, parsed[-1]
    assert NAME in mixed.probe_host.standing, "интерфейс зонда к её AWG не поднят"
    words = sorted({a[1] for a in acts if a[0] == "send"})
    assert all(pairid1.silent_below_floor(k) for k in words), f"такт собрал ей слово, которое ей идёт: {words}"
    assert mixed.reserve_quorum_other_view()["w"] == "see"


def test_the_prior_release_takes_and_counts_these_probes(mixed, prior):
    _acts, sent, parsed = _run(mixed, 3)
    seen = prior.probes_in(l="b", g=LINE["g"], members=LINE["members"], epoch=EPOCH, probes=sent)
    assert all(r is not None for r in seen["replies"]), seen["replies"]
    got = [Reply.parse(bytes.fromhex(r)) for r in seen["replies"]]
    assert [(r.l, r.g, r.e, r.s) for r in got] == [("b", LINE["g"], EPOCH, p.s) for p in parsed], \
        "ответ тега не тот, на который рассчитан голосующий этого сервера"
    assert seen["yes"] == ["a"] and seen["v"] == 3, seen
    assert seen["adopted"] == [], "проба этого сервера увела бы сервер 4.2.0 в следование"


def test_the_view_is_not_reset_by_the_next_ticks(mixed):
    _run(mixed, 3)
    v = mixed._qvoters[NAME]
    for _ in range(5):
        mixed.quorum_tick()
    assert mixed._qvoters.get(NAME) is v and v.view == "see", "голосующий пересоздан тактом"


def test_without_a_probe_config_from_before_nothing_is_probed(quo):
    rm.st_in(quo, version="4.2.0", caps=PRIOR, quo=dict(LINE))
    for _ in range(30):
        assert quo.quorum_tick() == []
        quo.clock.t += 1
    assert NAME not in quo.probe_host.standing
