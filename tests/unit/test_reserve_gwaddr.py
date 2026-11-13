"""Второй сервер пары называет шлюзам первого его адрес по линку пары и ведёт за ним свой зонд:
правила `Hints` (agent/reserve/session/gwaddr.py) и `ProbeAddr`
(agent/reserve/quorum/probeaddr.py) над модельными часами, без сервисов.

Цена ошибки: подсказка по несвежему рукопожатию — шлюзам называется адрес, где сервера уже
нет; подсказка каждым тактом — шум в гостевом канале, без повтора — шлюз, перезагрузившийся
без новой сессии, остаётся без адреса; зонд, оставленный на адресе без ответа, — свой взгляд
слеп навсегда; зонд, прыгающий на адрес линка пары при живом ответе, — взгляд кандидата
пляшет у сервера с двумя адресами.
"""
from __future__ import annotations

import pytest

from awgbot.agent.reserve.quorum.probeaddr import ProbeAddr
from awgbot.agent.reserve.session.gwaddr import READ_S, REPEAT_S, Hints
from awgbot.common import srvaddr as rule

pytestmark = pytest.mark.unit

OLD, NEW, OTHER = "198.51.100.4", "203.0.113.7", "203.0.113.99"
CONF = "[Interface]\nAddress = 169.254.88.2/32\n\n[Peer]\nAllowedIPs = 169.254.88.1/32\nEndpoint = 198.51.100.4:43125\n"
NAME = "awgqah"


class Clock:
    def __init__(self) -> None:
        self.wall, self.mono = 1_700_000_000.0, 9000.0

    def pass_s(self, seconds: float) -> None:
        self.wall += seconds
        self.mono += seconds


class Pair:
    """Пир линка пары в ядре: адрес и возраст рукопожатия; `reads` — сколько раз его читали."""

    def __init__(self, clock: Clock) -> None:
        self.clock, self.ep, self.age, self.readable, self.reads = clock, f"{OLD}:47101", 10, True, 0

    def read(self):
        self.reads += 1
        return (self.ep, int(self.clock.wall) - self.age, 1000) if self.readable else None


@pytest.fixture()
def clock() -> Clock:
    return Clock()


@pytest.fixture()
def pair(clock) -> Pair:
    return Pair(clock)


@pytest.fixture()
def hints(clock) -> Hints:
    return Hints(wall=lambda: clock.wall, mono=lambda: clock.mono, jitter=lambda s: s)


def _words(acts) -> list[tuple]:
    return [(a[1], a[3]["ip"]) for a in acts if a[0] == "gw" and a[2] == "addr"]


# ── подсказка шлюзам ─────────────────────────────────────────────────────────

def test_a_fresh_address_goes_to_the_named_gateways_once(hints, pair, clock):
    assert _words(hints.tick(pair.read, [1, 3])) == [(1, OLD), (3, OLD)]
    clock.pass_s(READ_S)
    assert hints.tick(pair.read, [1, 3]) == [], "тот же адрес назван снова до срока повтора"


def test_the_pair_peer_is_read_no_more_often_than_its_period(hints, pair, clock):
    hints.tick(pair.read, [1])
    for _ in range(READ_S // 5 - 1):
        clock.pass_s(5)
        hints.tick(pair.read, [1])
    assert pair.reads == 1
    clock.pass_s(5)
    hints.tick(pair.read, [1])
    assert pair.reads == 2


def test_a_changed_address_is_said_at_the_next_read(hints, pair, clock):
    hints.tick(pair.read, [1])
    pair.ep = f"{NEW}:47101"
    clock.pass_s(READ_S)
    assert _words(hints.tick(pair.read, [1])) == [(1, NEW)]


def test_a_port_change_alone_is_not_a_new_address(hints, pair, clock):
    hints.tick(pair.read, [1])
    pair.ep = f"{OLD}:50000"
    clock.pass_s(READ_S)
    assert hints.tick(pair.read, [1]) == []


def test_the_address_is_repeated_after_the_repeat_term_while_fresh(hints, pair, clock):
    hints.tick(pair.read, [1])
    clock.pass_s(REPEAT_S - READ_S)
    assert hints.tick(pair.read, [1]) == []
    clock.pass_s(READ_S)
    assert _words(hints.tick(pair.read, [1])) == [(1, OLD)]


@pytest.mark.parametrize("how", ["stale", "never", "unreadable", "name"])
def test_without_a_fresh_address_nothing_is_said(hints, pair, clock, how):
    if how == "stale":
        pair.age = rule.FRESH_S + 1
    elif how == "never":
        pair.read = lambda: (f"{OLD}:47101", None, 0)
    elif how == "unreadable":
        pair.readable = False
    else:
        pair.ep = "vpn.example.org:47101"
    assert hints.tick(pair.read, [1]) == [] and hints.addr == ""
    assert hints.first(1, [rule.CAP]) == [], "первым словом сессии назван несвежий адрес"


def test_an_address_that_went_stale_is_no_longer_the_first_word(hints, pair, clock):
    hints.tick(pair.read, [1])
    pair.age = rule.FRESH_S + 1
    clock.pass_s(READ_S)
    hints.tick(pair.read, [1])
    assert hints.first(1, [rule.CAP]) == []


def test_the_first_word_of_a_session_goes_only_to_a_gateway_that_knows_it(hints, pair):
    hints.tick(pair.read, [])
    assert _words(hints.first(2, ["rsv1", "quo1", rule.CAP])) == [(2, OLD)]
    assert hints.first(2, ["rsv1", "quo1", "rsvtg1"]) == [], "шлюз без addr1 получил слово"


def test_no_gateways_on_the_channel_is_not_a_reason_to_say_it_again_each_tick(hints, pair, clock):
    assert hints.tick(pair.read, []) == []
    clock.pass_s(READ_S)
    assert hints.tick(pair.read, [1]) == [], "адрес уже сказан: новый шлюз получает его первым словом сессии"


def test_the_reset_forgets_the_pair(hints, pair, clock):
    hints.tick(pair.read, [1])
    hints.reset()
    assert hints.addr == "" and hints.first(1, [rule.CAP]) == []
    assert _words(hints.tick(pair.read, [1])) == [(1, OLD)], "после снятия пары адрес новой не назван сразу"


# ── свой зонд ────────────────────────────────────────────────────────────────

class Probe:
    def __init__(self, clock: Clock) -> None:
        self.fresh = NEW
        self.rule = ProbeAddr(lambda: self.fresh, mono=lambda: clock.mono)

    def conf(self, view: str, conf: str = CONF) -> str:
        return self.rule.conf(NAME, conf, view)


@pytest.fixture()
def probe(clock) -> Probe:
    return Probe(clock)


MOVED = CONF.replace(OLD, NEW)


@pytest.mark.parametrize("view", ["see", "new", "held"])
def test_a_probe_that_is_not_blind_stays_on_its_config(probe, view):
    assert probe.conf(view) == CONF


@pytest.mark.parametrize("view", ["sus", "uns"])
def test_a_blind_probe_tries_the_address_the_pair_link_sees(probe, view):
    assert probe.conf(view) == MOVED


def test_no_fresh_address_or_the_same_address_changes_nothing(probe):
    probe.fresh = ""
    assert probe.conf("uns") == CONF
    probe.fresh = OLD
    assert probe.conf("uns") == CONF


def test_an_answer_within_the_term_keeps_the_substitution(probe, clock):
    probe.conf("uns")
    clock.pass_s(20)
    assert probe.conf("see") == MOVED
    clock.pass_s(10 * rule.PROBE_S)
    assert probe.conf("see") == MOVED
    assert probe.conf("uns") == MOVED, "державшийся адрес снят по одному «не вижу» (сервер мог просто упасть)"


def test_without_an_answer_the_probe_goes_back_and_waits_ten_minutes(probe, clock):
    probe.conf("uns")
    clock.pass_s(rule.PROBE_S - 1)
    assert probe.conf("uns") == MOVED, "возврат до срока"
    clock.pass_s(1)
    assert probe.conf("uns") == CONF
    clock.pass_s(rule.RETRY_S - 1)
    assert probe.conf("uns") == CONF, "тот же адрес раньше срока"
    clock.pass_s(1)
    assert probe.conf("uns") == MOVED


def test_another_fresh_address_is_tried_without_waiting(probe, clock):
    probe.conf("uns")
    clock.pass_s(rule.PROBE_S)
    assert probe.conf("uns") == CONF
    probe.fresh = OTHER
    assert probe.conf("uns") == CONF.replace(OLD, OTHER)


def test_a_kept_address_gives_way_when_it_went_silent_and_the_pair_link_sees_another(probe, clock):
    probe.conf("uns")
    probe.conf("see")
    probe.fresh = OTHER
    assert probe.conf("see") == MOVED, "зонд отвечает — адрес не меняется"
    assert probe.conf("uns") == CONF.replace(OLD, OTHER)


def test_the_substitution_ends_when_the_config_caught_up(probe):
    probe.conf("uns")
    probe.conf("see")
    assert probe.conf("see", MOVED) == MOVED
    probe.fresh = OTHER
    assert probe.conf("see", MOVED) == MOVED, "после того как конфиг догнал, подстановка осталась в памяти"


def test_the_reset_drops_the_substitution_and_the_tries(probe, clock):
    probe.conf("uns")
    probe.rule.reset()
    assert probe.conf("see") == CONF
    probe.conf("uns")
    clock.pass_s(rule.PROBE_S)
    probe.conf("uns")
    probe.rule.reset()
    assert probe.conf("uns") == MOVED, "счёт попыток пережил снятие пары"


def test_each_probe_interface_has_its_own_substitution(probe, clock):
    assert probe.rule.conf("awgqah", CONF, "uns") == MOVED
    assert probe.rule.conf("awgqbh", CONF, "see") == CONF
