"""Второй сервер пары на сервисах: адрес первого по линку пары — его шлюзам словом `addr`
(session/gwguest + gwaddr) и своему зонду кворума к нему (quorum/probes + probeaddr).

Мир — резерв «Alpha» (сторона `a`) в паре с «Beta» (`box`, `Cand` из
tests/integration/_reserve_vote_common.py): шлюзы «Beta» — слоты 1 и 2 на гостевом канале,
свой взгляд — голосующий зонда `awgqbh`. Пир линка пары — в ядре подставной службы хоста
(`core_inproc`, интерфейсы `Awg`); часы подсказки — модельные часы мира.

Цена ошибки: подсказка шлюзу без `addr1` — слово, которого прежний шлюз не знает, на каждой
сессии; подсказка по мёртвому линку пары — шлюзам называется адрес, где сервера нет; свой
зонд, не идущий за адресом, — кандидат с «не вижу» забирает пользователей живого сервера
через полторы минуты после смены его адреса, вместо долгого срока «сам вижу лидера».
"""
from __future__ import annotations

import base64

import pytest

from awgbot.agent.reserve.session.gwaddr import READ_S, REPEAT_S, Hints
from awgbot.common import srvaddr
from awgbot.util import pairproto

from tests.integration import _reserve_common as rc
from tests.integration._reserve_vote_common import GW_CAPS, LINE, T_UP, Cand, box, gw_sent

pytestmark = pytest.mark.integration
rsv = rc.rsv
__all__ = ["box"]

PEER_PUB = base64.b64encode(b"\xab" * 32).decode()
OLD, NEW = "198.51.100.7", "203.0.113.7"
NEW_CAPS = [*GW_CAPS, srvaddr.CAP]
PROBE = (f"[Interface]\nAddress = 169.254.88.66/32\nPrivateKey = DUMMY\n\n[Peer]\nPublicKey = DUMMY\n"
         f"AllowedIPs = 169.254.88.65/32\nEndpoint = {OLD}:45871\n")
NAME = f"awgq{LINE}h"


class Pair:
    """Пир линка пары в ядре подставного хоста: откуда ядро видит вторую сторону и как давно."""

    def __init__(self, box, core_inproc):
        self.box = box
        self.awg = core_inproc.awg()
        self.awg.kernel["awgpair"] = {PEER_PUB: ["10.99.98.1/32"]}

    def seen(self, ip: str, *, age: int = 10) -> None:
        self.awg.live[PEER_PUB] = (f"{ip}:47101", int(self.box.clock.time()) - age, 1000, 99)


@pytest.fixture()
def world(box, core_inproc):
    """Резерв с подсказкой на модельных часах; вторая сторона видна по линку пары с прежнего адреса."""
    box.s.rsv_gwaddr = Hints(wall=box.clock.time, mono=box.clock.monotonic, jitter=lambda s: s)
    pair = Pair(box, core_inproc)
    pair.seen(OLD)
    box.pair = pair
    return box


def _addr(acts) -> list[tuple]:
    out = gw_sent(acts, "addr")
    for _slot, body in out:
        assert pairproto.check(pairproto.GUEST_PROTO, "addr", body, pairproto.RESERVE) == body, "слово не по словарю"
    return [(slot, body["ip"]) for slot, body in out]


def _read(world) -> list[tuple]:
    world.advance(READ_S)
    return world.tick()


# ── подсказка шлюзам ─────────────────────────────────────────────────────────

def test_the_address_goes_only_to_gateways_that_named_the_capability(world):
    world.hello(1, caps=NEW_CAPS)
    world.hello(2)                                         # шлюз прежней версии: addr1 не назвал
    assert _addr(world.tick()) == [(1, OLD)]


def test_a_new_session_gets_the_fresh_address_as_a_first_word(world):
    world.tick()                                           # адрес прочитан, шлюзов на канале ещё нет
    acts = world.hello(1, caps=NEW_CAPS)
    assert _addr(acts) == [(1, OLD)]
    assert [a[2] for a in acts][0] == "state", "прежнее первое слово сессии сдвинуто"
    assert _addr(world.hello(2)) == [], "шлюз без addr1 получил слово"


def test_a_changed_address_is_said_and_the_same_one_is_not_repeated_each_tick(world):
    world.hello(1, caps=NEW_CAPS)
    world.tick()
    world.pair.seen(NEW)
    assert _addr(_read(world)) == [(1, NEW)]
    assert _addr(_read(world)) == [], "тот же адрес каждым чтением"
    world.advance(REPEAT_S)
    world.pair.seen(NEW)
    assert _addr(world.tick()) == [(1, NEW)], "повтора по сроку нет"


def test_a_stale_pair_link_says_nothing(world):
    world.hello(1, caps=NEW_CAPS)
    world.pair.seen(NEW, age=srvaddr.FRESH_S + 1)
    assert _addr(world.tick()) == []
    assert _addr(world.hello(2, caps=NEW_CAPS)) == []


def test_without_a_pair_the_memory_is_dropped(world):
    world.hello(1, caps=NEW_CAPS)
    world.tick()
    assert world.s.rsv_gwaddr.addr == OLD
    world.s.db.reserve_peer_delete()
    assert not world.s.reserve_paired(), "условие теста: пары нет"
    assert world.tick() == [] and world.s.rsv_gwaddr.addr == ""


# ── свой зонд ────────────────────────────────────────────────────────────────

@pytest.fixture()
def c(world, monkeypatch):
    cand = Cand(world, monkeypatch)
    world.s.rsv_update("rsv_probes", mine={NAME: {"conf": PROBE, "g": 1}})
    world.tick()                                           # адрес второй стороны по линку пары прочитан
    return cand


def _probe_conf(c) -> str:
    return c.s.reserve_quorum_probe_ifaces()[NAME]["conf"]


def test_the_own_probe_follows_the_pair_link_address_when_it_went_blind(c):
    assert _probe_conf(c) == PROBE, "зонд, который видит, тронут"
    c.b.pair.seen(NEW)
    _read(c.b)
    assert _probe_conf(c) == PROBE, "подстановка при взгляде «вижу»"
    c.own("uns")
    assert _probe_conf(c) == srvaddr.with_host(PROBE, NEW)
    assert c.s.reserve_probes()["mine"][NAME]["conf"] == PROBE, "принятый конфиг зонда переписан"


def test_the_address_the_config_already_has_is_not_a_substitution(c):
    c.own("uns")
    assert _probe_conf(c) == PROBE


def test_removing_the_pair_drops_the_substitution(c, monkeypatch):
    c.b.pair.seen(NEW)
    _read(c.b)
    c.own("uns")
    assert _probe_conf(c) != PROBE
    monkeypatch.setattr(c.s, "reserve_probe_peers_sync", lambda m: None)
    c.s.reserve_quorum_drop()
    c.s._qvoters[NAME] = c.v
    c.own("see")
    assert _probe_conf(c) == PROBE, "подстановка пережила удаление пары"


def test_a_candidate_whose_probe_caught_up_sees_the_leader_and_does_not_take_at_t_up(c):
    """Вход в существующий случай «кандидат сам видит лидера»: шлюзы говорят «нет» (ещё не догнали
    адрес), свой зонд на адресе линка пары отвечает — за T_up кандидат не забирает."""
    c.b.pair.seen(NEW)
    _read(c.b)
    c.own("uns")
    c.view(1, "uns")
    c.view(2, "uns")
    acts = c.tick()
    assert _probe_conf(c) == srvaddr.with_host(PROBE, NEW)
    c.own("see")                                           # ответ зонда с нового адреса
    acts += c.run(T_UP + 10)
    assert not gw_sent(acts, "qtake"), "кандидат, чей зонд видит лидера, забрал пользователей за T_up"
    assert _probe_conf(c) == srvaddr.with_host(PROBE, NEW), "ответивший зонд снят с адреса"


def test_without_the_substitution_the_same_votes_take_at_t_up(c):
    """Контроль: тот же расклад без свежего адреса линка пары — свой взгляд остаётся «не вижу»,
    и кандидат забирает."""
    c.b.pair.seen(NEW, age=srvaddr.FRESH_S + 1)
    _read(c.b)
    c.own("uns")
    c.view(1, "uns")
    c.view(2, "uns")
    acts = c.tick() + c.run(T_UP)
    assert _probe_conf(c) == PROBE
    assert gw_sent(acts, "qtake"), "условие контроля: без подстановки кандидат забирает"
