"""Правило шлюза «проба адреса сервера AWG по подсказке резерва» (agent/gw/reserve/srvaddr.py)
над подставным портом хоста и модельными часами.

Подсказка — слово, а не команда: пока свой сервер виден, она не делает ничего; иначе адрес
ставится пиру линка в ядре и в конфиг зонда на срок пробы и остаётся, только если
рукопожатие линка стало новее начала пробы. Нет — всё возвращается. Пределы: один адрес
не чаще раза в десять минут, разных адресов за час — не больше трёх.

Цена ошибки: подсказка, принятая при живом линке, — захваченный резерв уводит линк шлюза
с рабочего адреса; адрес, оставленный без рукопожатия, — шлюз молча сидит на чужом
адресе; нет возврата — линк не вернётся на прежний адрес до перезапуска; нет пределов —
шлюз по слову резерва перебирает адреса без конца; выученный адрес, не поставленный
снова после подъёма линка из конфига, — минута без линка превращается в «навсегда».
"""
from __future__ import annotations

import pytest

from awgbot.agent.gw.reserve.srvaddr import LEARNED_S, REASSERT_S, LinkPeer, SrvAddr
from awgbot.common import srvaddr as rule

pytestmark = pytest.mark.unit

PUB = "DUMMY-link-peer"
OLD, NEW, OTHER = "198.51.100.4", "203.0.113.7", "203.0.113.99"
PORT = 47101
CONF = "[Interface]\nAddress = 169.254.88.5/32\n\n[Peer]\nAllowedIPs = 169.254.88.1/32\nEndpoint = 198.51.100.4:43125\n"


class Host:
    """Ядро линка слота и зонд: `endpoint`/`handshake` — что показывает ядро, `sets` — что в него
    ставили, `answer` — на каком адресе сервер отвечает рукопожатием (None — нигде)."""

    def __init__(self) -> None:
        self.wall = 1_700_000_000.0
        self.mono = 5000.0
        self.endpoint = f"{OLD}:{PORT}"
        self.handshake: int | None = int(self.wall) - 3600
        self.readable = True
        self.probe_sees = False
        self.set_ok = True
        self.sets: list[str] = []
        self.answer: str | None = None

    def link_peer(self) -> LinkPeer | None:
        return LinkPeer(PUB, self.endpoint, self.handshake) if self.readable else None

    def link_endpoint(self, pub: str, endpoint: str) -> bool:
        assert pub == PUB
        if not self.set_ok:
            return False
        self.sets.append(endpoint)
        self.endpoint = endpoint
        return True

    def server_seen(self) -> bool:
        return self.probe_sees

    def pass_s(self, seconds: float) -> None:
        """Время идёт; сервер на адресе `answer` отвечает рукопожатием, если ядро стучится туда."""
        self.wall += seconds
        self.mono += seconds
        if self.answer is not None and self.endpoint == f"{self.answer}:{PORT}":
            self.handshake = int(self.wall)


@pytest.fixture()
def host() -> Host:
    return Host()


@pytest.fixture()
def rule_of(host) -> SrvAddr:
    return SrvAddr(host, wall=lambda: host.wall, mono=lambda: host.mono)


def _ticks(sa: SrvAddr, host: Host, seconds: int, step: int = 5) -> list[tuple]:
    out: list[tuple] = []
    for _ in range(seconds // step):
        host.pass_s(step)
        out += sa.tick()
    return out


# ── когда подсказка ничего не делает ─────────────────────────────────────────

def test_a_hint_while_the_link_handshake_is_fresh_does_nothing(host, rule_of):
    host.handshake = int(host.wall) - rule.FRESH_S
    assert rule_of.hint(NEW) == "skip:seen"
    assert host.sets == [] and rule_of.probe_conf(CONF) == CONF


def test_a_hint_while_the_probe_sees_the_server_does_nothing(host, rule_of):
    host.probe_sees = True
    assert rule_of.hint(NEW) == "skip:seen" and host.sets == []


def test_an_unreadable_link_is_not_a_dead_server(host, rule_of):
    host.readable = False
    assert rule_of.hint(NEW) == "skip:unknown" and host.sets == []


@pytest.mark.parametrize("ip", ["0.0.0.0", "127.0.0.1", "224.0.0.9", "255.255.255.255", "vpn.example.org", "", None])
def test_an_address_out_of_form_is_dropped(host, rule_of, ip):
    assert rule_of.hint(ip) == "skip:form" and host.sets == []


def test_the_address_the_link_already_has_is_not_probed(host, rule_of):
    assert rule_of.hint(OLD) == "skip:same" and host.sets == []


def test_without_an_address_in_the_kernel_there_is_no_port_and_no_probe(host, rule_of):
    host.endpoint = ""
    assert rule_of.hint(NEW) == "skip:port" and host.sets == []


def test_an_address_the_kernel_refused_is_not_a_probe(host, rule_of):
    host.set_ok = False
    assert rule_of.hint(NEW) == "skip:set"
    host.set_ok = True
    assert rule_of.hint(NEW) == "probe", "несостоявшаяся проба заняла предел частоты"


# ── проба ────────────────────────────────────────────────────────────────────

def test_the_probe_puts_the_address_into_the_link_and_the_probe_config(host, rule_of):
    assert rule_of.hint(NEW) == "probe"
    assert host.sets == [f"{NEW}:{PORT}"], "порт — прежний, тот, что у адреса пира в ядре"
    assert rule_of.probe_conf(CONF) == CONF.replace(OLD, NEW), "зонд пробует тот же адрес, порт свой"


def test_a_handshake_newer_than_the_start_keeps_the_address(host, rule_of):
    host.answer = NEW
    rule_of.hint(NEW)
    acts = _ticks(rule_of, host, 10)
    assert acts == [("push",)], "адрес подтверждён — снимок серверу сейчас, один раз"
    assert host.sets == [f"{NEW}:{PORT}"], "подтверждённый адрес переставлен или возвращён"
    assert rule_of.seen() == NEW
    assert _ticks(rule_of, host, 300) == []


def test_without_a_handshake_everything_goes_back_after_the_probe_term(host, rule_of):
    rule_of.hint(NEW)
    assert _ticks(rule_of, host, rule.PROBE_S - 5) == [] and host.sets == [f"{NEW}:{PORT}"], "возврат до срока"
    assert _ticks(rule_of, host, 5) == []
    assert host.sets == [f"{NEW}:{PORT}", f"{OLD}:{PORT}"], "линк не вернулся на адрес, стоявший до пробы"
    assert rule_of.probe_conf(CONF) == CONF, "зонд не вернулся на текст документа"
    assert rule_of.seen() == "", "адрес без рукопожатия назван серверу"


def test_an_old_handshake_does_not_confirm_the_probe(host, rule_of):
    """Рукопожатие, бывшее до пробы, — не доказательство нового адреса."""
    host.handshake = int(host.wall) - rule.FRESH_S - 1
    rule_of.hint(NEW)
    _ticks(rule_of, host, rule.PROBE_S)
    assert host.endpoint == f"{OLD}:{PORT}"


def test_a_second_hint_during_the_probe_waits(host, rule_of):
    rule_of.hint(NEW)
    assert rule_of.hint(OTHER) == "skip:busy" and host.sets == [f"{NEW}:{PORT}"]


def test_the_probe_ends_even_if_the_link_became_unreadable(host, rule_of):
    rule_of.hint(NEW)
    host.readable = False
    _ticks(rule_of, host, rule.PROBE_S)
    assert host.sets[-1] == f"{OLD}:{PORT}" and rule_of.probe_conf(CONF) == CONF


# ── пределы ──────────────────────────────────────────────────────────────────

def test_the_same_address_is_not_probed_again_for_ten_minutes(host, rule_of):
    rule_of.hint(NEW)
    _ticks(rule_of, host, rule.PROBE_S)
    assert rule_of.hint(NEW) == "skip:recent"
    _ticks(rule_of, host, rule.RETRY_S - rule.PROBE_S - 5)
    assert rule_of.hint(NEW) == "skip:recent"
    _ticks(rule_of, host, 5)
    assert rule_of.hint(NEW) == "probe"


def test_no_more_than_three_addresses_an_hour(host, rule_of):
    for ip in ("203.0.113.1", "203.0.113.2", "203.0.113.3"):
        assert rule_of.hint(ip) == "probe"
        _ticks(rule_of, host, rule.PROBE_S)
    assert rule_of.hint("203.0.113.4") == "skip:many"
    assert len(host.sets) == 6, "четвёртый адрес за час попал в ядро"
    _ticks(rule_of, host, rule.HOUR_S - 3 * rule.PROBE_S)
    assert rule_of.hint("203.0.113.4") == "probe", "через час после первой пробы место не освободилось"


# ── выученный адрес ──────────────────────────────────────────────────────────

def _learned(host: Host, sa: SrvAddr) -> None:
    host.answer = NEW
    sa.hint(NEW)
    assert _ticks(sa, host, 5) == [("push",)]


def test_the_probe_config_stays_on_the_learned_address_only_if_the_probe_answered(host, rule_of):
    _learned(host, rule_of)
    assert rule_of.probe_conf(CONF) == CONF.replace(OLD, NEW), "до срока пробы зонд ещё может ответить"
    _ticks(rule_of, host, rule.PROBE_S)
    assert rule_of.probe_conf(CONF) == CONF, "зонд не ответил за срок — обратно на текст документа"
    assert host.endpoint == f"{NEW}:{PORT}", "линк подтвердился — он остаётся"


def test_a_probe_that_answered_keeps_the_learned_address_while_it_is_remembered(host, rule_of):
    _learned(host, rule_of)
    host.probe_sees = True
    _ticks(rule_of, host, rule.PROBE_S)
    assert rule_of.probe_conf(CONF) == CONF.replace(OLD, NEW)
    _ticks(rule_of, host, LEARNED_S)
    assert rule_of.probe_conf(CONF) == CONF, "память выученного адреса не кончилась"


def test_the_learned_address_is_put_again_after_the_link_came_up_from_its_config(host, rule_of):
    _learned(host, rule_of)
    _ticks(rule_of, host, REASSERT_S)
    host.endpoint, host.handshake = f"{OLD}:{PORT}", int(host.wall) - rule.FRESH_S - 60   # линк поднят из конфига
    before = len(host.sets)
    _ticks(rule_of, host, REASSERT_S)
    assert host.sets[before:] == [f"{NEW}:{PORT}"], "выученный адрес не поставлен снова (или поставлен не раз)"


def test_a_live_link_on_another_address_is_left_alone(host, rule_of):
    _learned(host, rule_of)
    host.answer = OLD
    host.endpoint = f"{OLD}:{PORT}"                         # документ вернул прежний адрес, и сервер там отвечает
    before = len(host.sets)
    _ticks(rule_of, host, 3 * REASSERT_S)
    assert host.sets[before:] == []


def test_the_learned_address_is_forgotten_after_its_term(host, rule_of):
    _learned(host, rule_of)
    _ticks(rule_of, host, LEARNED_S)
    host.endpoint, host.handshake = f"{OLD}:{PORT}", int(host.wall) - 3600
    before = len(host.sets)
    _ticks(rule_of, host, 3 * REASSERT_S)
    assert host.sets[before:] == [], "адрес ставится в ядро после срока памяти"


# ── поле снимка ──────────────────────────────────────────────────────────────

def test_the_snapshot_field_is_the_kernel_address_only_with_a_fresh_handshake(host, rule_of):
    assert rule_of.seen() == "", "линк не свежий"
    host.handshake = int(host.wall) - 10
    assert rule_of.seen() == OLD
    host.readable = False
    assert rule_of.seen() == "", "не узнать — поля нет"

