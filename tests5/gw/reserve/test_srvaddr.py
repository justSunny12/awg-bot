"""Подсказка адреса своего сервера (`addr{ip}` гостевого канала): пробуется, только когда свой сервер не виден;
одноадресный IPv4; адрес — пиру линка в ядре (порт прежний) на `PROBE_S`, остаётся только при рукопожатии новее
начала пробы, иначе линк возвращается на прежний адрес; тот же адрес — не раньше `RETRY_S`, разных за час — не
больше `HOUR_MAX`, вторая проба не начинается, пока идёт первая; конфиги не правятся.

Цена ошибки: проба при живом линке рвёт связь со своим сервером по чужой подсказке; адрес, оставленный без
рукопожатия, — шлюз смотрит в пустоту до перезапуска; правленый конфиг — отпечаток стоящего возвращает мёртвый
адрес по кругу; проба без пределов — подставной резерв гоняет линк по адресам.
"""
from __future__ import annotations

from datetime import timedelta

import pytest

from awgbot.agent.gw.host.model import LinkPeer
from awgbot.agent.wire.pair.guest import GwAddr, GwState
from awgbot.common import srvaddr

from . import _make as M


def _stale(rig, *, peer_addr: str | None = M.PRIMARY_IP, handshake: str | None = None) -> None:
    rig.gw.reset("link").answer("link", M.link_fact(fresh=False))
    rig.gw.reset("link_peer").answer("link_peer", LinkPeer(pub=M.PUB, addr=peer_addr, port=51820,  # type: ignore[arg-type]
                                                           handshake=handshake, alive=False))   # type: ignore[arg-type]


def _hint(rig, rsv, ip: str) -> None:
    rsv.say(GwAddr(ip=ip))
    rsv.sync()


def _puts(rig) -> list[str]:
    return [a["addr"] for a in rig.gw.calls_of("link_peer_put")]


@pytest.fixture()
def rsv(rig):
    rig.put()
    r = rig.guest()
    r.say(GwState(state="idle", move=0, e=M.E))
    r.sync()
    return r


def test_a_hint_while_the_link_handshake_is_fresh_does_nothing(rig, rsv):
    _hint(rig, rsv, M.NEW_IP)
    rig.tick(5)
    assert _puts(rig) == []


def test_an_unreadable_link_peer_is_not_a_dead_server(rig, rsv):
    rig.gw.reset("link").answer("link", M.link_fact(fresh=False))
    rig.gw.reset("link_peer").answer("link_peer", None)
    _hint(rig, rsv, M.NEW_IP)
    rig.tick(5)
    assert _puts(rig) == [], "не узнать пира — не повод пробовать чужой адрес"


@pytest.mark.parametrize("ip", ["127.0.0.1", "0.0.0.0", "224.0.0.5", "255.255.255.255"])
def test_an_address_out_of_form_is_dropped(rig, rsv, ip):
    assert srvaddr.unicast(ip) == ""
    _stale(rig)
    _hint(rig, rsv, ip)
    rig.tick(5)
    assert _puts(rig) == []


def test_the_address_the_link_already_has_is_not_probed(rig, rsv):
    _stale(rig)
    _hint(rig, rsv, M.PRIMARY_IP)
    rig.tick(5)
    assert _puts(rig) == []


def test_the_probe_puts_the_address_to_the_kernel_with_the_old_port_and_touches_no_config(rig, rsv):
    _stale(rig)
    _hint(rig, rsv, M.NEW_IP)
    rig.tick(5)
    puts = rig.gw.calls_of("link_peer_put")
    assert [(a["addr"], a["port"]) for a in puts] == [(M.NEW_IP, 51820)]
    assert not {"apply", "link_switch", "uplink_put"} & set(rig.gw.ops()), "подсказка правит конфиг"
    assert len(rig.host.calls_of("link.gw_rsv_up")) == 1, "линк к резерву ради подсказки не трогается"


def test_the_probe_also_points_the_server_probe_of_the_quorum(rig, rsv):
    """Зонд к серверу встаёт на подсказанный адрес ближайшим тактом голосующего (конфиг зонда — в памяти)."""
    rig.qput()
    ups = len(rig.host.calls_of("zone.quo_up"))
    _stale(rig)
    _hint(rig, rsv, M.NEW_IP)
    rig.tick(5)
    rig.qtick()
    eps = [a["probe"].endpoint for a in rig.host.calls_of("zone.quo_up")[ups:]]
    assert any(ep.startswith(M.NEW_IP + ":") for ep in eps), f"зонд к серверу не смотрит на подсказанный адрес: {eps}"


def test_a_handshake_newer_than_the_start_keeps_the_address(rig, rsv):
    _stale(rig)
    _hint(rig, rsv, M.NEW_IP)
    rig.tick(5)
    after = (rig.clock.now() + timedelta(seconds=10)).isoformat(timespec="seconds")
    _stale(rig, peer_addr=M.NEW_IP, handshake=after)
    for _ in range(25):
        rig.tick(5)
    assert _puts(rig) == [M.NEW_IP], "рукопожатие на новом адресе — адрес остаётся"


def test_a_confirmed_address_is_a_commit_of_the_module(rig, rsv):
    """Выученный адрес — снимок серверу сразу: подтверждение пишет отметку (коммит модуля будит такт снимка), а сам
    адрес на диск не идёт."""
    commits: list = []
    rig.st.kernel.on_commit(commits.append)
    _stale(rig)
    _hint(rig, rsv, M.NEW_IP)
    rig.tick(5)
    after = (rig.clock.now() + timedelta(seconds=10)).isoformat(timespec="seconds")
    _stale(rig, peer_addr=M.NEW_IP, handshake=after)
    commits.clear()
    rig.tick(15)
    assert any("gw.reserve" in c.owners for c in commits), "подтверждённый адрес — без коммита модуля"
    rig.restart()
    _stale(rig)                                  # линк поднят из конфига на прежний адрес и молчит
    puts = len(_puts(rig))
    for _ in range(30):
        rig.tick(5)
    assert _puts(rig)[puts:] == [], "выученный адрес пережил перезапуск — значит, лежит на диске"


def test_a_probe_without_confirmation_commits_nothing(rig, rsv):
    commits: list = []
    rig.st.kernel.on_commit(commits.append)
    _stale(rig)
    _hint(rig, rsv, M.NEW_IP)
    rig.tick(5)
    commits.clear()
    rig.tick(100)
    assert not any("gw.reserve" in c.owners for c in commits), "проба без подтверждения закоммитила"


def test_without_a_handshake_the_link_goes_back_after_the_probe_term(rig, rsv):
    _stale(rig)
    _hint(rig, rsv, M.NEW_IP)
    rig.tick(5)
    rig.tick(60)
    assert _puts(rig) == [M.NEW_IP], "раньше срока пробы адрес не возвращается"
    rig.tick(40)
    assert _puts(rig) == [M.NEW_IP, M.PRIMARY_IP], "без рукопожатия — линк на прежний адрес"


def test_an_old_handshake_does_not_confirm_the_probe(rig, rsv):
    before = (rig.clock.now() - timedelta(seconds=600)).isoformat(timespec="seconds")
    _stale(rig, handshake=before)
    _hint(rig, rsv, M.NEW_IP)
    rig.tick(5)
    for _ in range(20):
        rig.tick(5)
    assert _puts(rig)[-1] == M.PRIMARY_IP


def test_a_second_hint_during_the_probe_waits(rig, rsv):
    _stale(rig)
    _hint(rig, rsv, M.NEW_IP)
    rig.tick(5)
    _hint(rig, rsv, "203.0.113.78")
    rig.tick(5)
    assert _puts(rig) == [M.NEW_IP], "вторая проба началась, пока шла первая"


def test_the_same_address_is_not_probed_again_for_ten_minutes(rig, rsv):
    _stale(rig)
    _hint(rig, rsv, M.NEW_IP)
    rig.tick(5)
    rig.tick(100)
    assert _puts(rig) == [M.NEW_IP, M.PRIMARY_IP]
    _hint(rig, rsv, M.NEW_IP)
    rig.tick(300)
    assert _puts(rig).count(M.NEW_IP) == 1, "тот же адрес — раньше 10 минут"
    rig.tick(srvaddr.RETRY_S)
    _hint(rig, rsv, M.NEW_IP)
    rig.tick(5)
    assert _puts(rig).count(M.NEW_IP) == 2


def test_no_more_than_three_addresses_an_hour(rig, rsv):
    _stale(rig)
    for i in range(4):
        _hint(rig, rsv, f"203.0.113.{80 + i}")
        rig.tick(5)
        rig.tick(100)
    tried = [a for a in _puts(rig) if a != M.PRIMARY_IP]
    assert tried == ["203.0.113.80", "203.0.113.81", "203.0.113.82"], f"больше трёх адресов за час: {tried}"
