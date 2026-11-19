"""Стороны постоянных линков шлюзов основы в зоне (`reserve/zone`): слово `slots` → стороны и `slots_ok`, повтор,
снятие, порты, оболочка зоны, счётчики приёма сторон и клонов.

Цена ошибки: стороны линка не сходятся ключами, PSK, адресами /30 или портом — гостевой канал не поднимется, шлюз
основы не голосует, и при падении основы переезд — только по аварийному коду; повтор `slots`, сменивший ключ или порт
стороны, рвёт уже поднятый линк шлюза; сторона снятого слота остаётся слушать порт; ключ шлюза не по форме уходит
строкой в конфиг; непрочитанный счётчик, прочитанный нулём, — бот резерва видит тишину шлюза, а половина суммы клонов
— ложный прирост трафика через второй сервер.
"""
from __future__ import annotations

import base64
import ipaddress
from dataclasses import replace

import pytest

from awgbot.agent.peers.model import Head, Iface
from awgbot.agent.reserve.zone.model import PORT_HI, PORT_LO, PORT_TRIES, CloneCount, ZoneRefused
from awgbot.agent.wire.pair.words import ZoneSide
from awgbot.core.iface.model import PeerState
from awgbot.core.zone.confs import render_link
from awgbot.core.zone.model import ZoneLive
from tests5.reserve.zone import _make as M
from tests5.reserve.zone._make import CHANNEL_PORT, KEEPALIVE, OWN_HOST, RSV_CIDRS, ask, refusal, side_iface, zone_state


@pytest.fixture
def rig(tmp_path) -> M.Rig:
    r = M.make(tmp_path)
    r.set("link_put", True)
    r.set("link_del", True)
    r.set("shell", ())
    return r


def _lines(conf, section: str, key: str) -> list[str]:
    return [ln.value for ln in conf.lines if ln.section == section and ln.key == key]


def _by_slot(sides) -> dict[int, ZoneSide]:
    return {s.slot: s for s in sides}


def _peer(rx: int, tx: int = 0) -> PeerState:
    return PeerState(pub=M.gw_key(), endpoint=None, allowed=(), handshake=None, rx=rx, tx=tx,   # type: ignore[arg-type]
                     keepalive=None)


# ── links_put: новая сторона ─────────────────────────────────────────────────
def test_each_asked_slot_gets_a_side_with_its_own_key_port_and_link_net(rig):
    sides = _by_slot(rig.zone.links_put([ask(1), ask(2)]))
    assert sorted(sides) == [1, 2], "сторона не на каждый слот основы"
    for s in sides.values():
        assert PORT_LO <= s.port < PORT_HI, f"порт стороны {s.port} вне границ договора"
        assert s.cidr in RSV_CIDRS, f"/30 стороны {s.cidr} не из reserve.rsv_cidrs"
        assert s.host == OWN_HOST, "адрес сторон зоны для шлюзов — не собственный адрес сервера"
        assert s.chan == CHANNEL_PORT, "порт гостевого канала не из настроек"
        assert len(base64.b64decode(s.pub)) == 32, "открытый ключ стороны не по форме"
    assert sides[1].port != sides[2].port, "две стороны на одном порту"
    assert sides[1].cidr != sides[2].cidr, "две стороны в одной /30"
    assert sides[1].pub != sides[2].pub, "у двух сторон один ключ"


def test_the_side_config_pairs_with_the_gateway(rig):
    """Конфиг стороны зоны: пир — шлюз основы с его ключом и PSK, свой ключ — от открытого ключа ответа, порт и
    первый адрес /30 — ответа, keepalive — из настроек, параметры протокола — те же, что ушли основе."""
    a = ask(1)
    side = rig.zone.links_put([a])[0]
    (call,) = rig.calls("link_put")
    assert call["iface"] == side_iface(1)
    conf = call["conf"]
    assert conf.kind == "link", "конфиг стороны не вида link — служба хоста его отвергнет"
    render_link(conf)                     # белый список стороны линка зоны у службы хоста: не по нему — отказ записи
    assert _lines(conf, "Peer", "PublicKey") == [a.pub], "пир стороны — не шлюз основы"
    assert _lines(conf, "Peer", "PresharedKey") == [a.psk], "PSK стороны разошёлся с PSK шлюза"
    assert [M.pub_of(p) for p in _lines(conf, "Interface", "PrivateKey")] == [side.pub], \
        "открытый ключ в slots_ok не от закрытого ключа конфига"
    assert _lines(conf, "Interface", "ListenPort") == [str(side.port)]
    net = ipaddress.ip_network(side.cidr)
    zone_addr = str(list(net.hosts())[0])
    (addr,) = _lines(conf, "Interface", "Address")
    assert addr.split("/")[0] == zone_addr, "зона — не первый адрес /30"
    assert _lines(conf, "Peer", "PersistentKeepalive") == [KEEPALIVE]
    for p in side.obf:
        assert _lines(conf, "Interface", p.key) == [p.value], f"параметр {p.key} в конфиге и в slots_ok разошёлся"


def test_sides_raise_the_zone_shell(rig):
    rig.zone.links_put([ask(1)])
    assert rig.calls("shell"), "стороны есть, а оболочка зоны не поднята"
    assert rig.calls("shell")[-1]["channel_port"] == CHANNEL_PORT


def test_a_failing_shell_does_not_fail_the_sides(rig):
    """Отказ оболочки — строка журнала; ответ `slots_ok` всё равно уходит."""
    rig.fail("shell", ZoneRefused("refused", "netns"))
    assert [s.slot for s in rig.zone.links_put([ask(1)])] == [1]


def test_a_port_of_the_other_side_is_never_given_to_a_side(rig):
    """Порты AWG второй стороны займут её клоны у этого хоста."""
    taken = (PORT_LO, PORT_LO + 1, PORT_LO + 2, PORT_LO + 3)
    rig.peer[0] = M.peer_st(ports=taken)
    sides = rig.zone.links_put([ask(n) for n in (1, 2, 3)])
    assert not {s.port for s in sides} & set(taken), "сторона заняла порт клона второй стороны"


@pytest.mark.parametrize("field, value", [("pub", "DUMMY-not-a-key"), ("psk", "DUMMY\nPostUp = sh"),
                                          ("pub", ""), ("psk", "A" * 44)])
def test_a_gateway_key_out_of_shape_skips_its_side(rig, field, value):
    """Ключи шлюзов называет вторая сторона, а идут они строками в конфиг: не по форме — сторона пропускается."""
    bad = ask(2, **{field: value})
    sides = rig.zone.links_put([ask(1), bad])
    assert [s.slot for s in sides] == [1], "сторона с ключом не по форме попала в ответ"
    assert [c["iface"] for c in rig.calls("link_put")] == [side_iface(1)], "ключ не по форме ушёл в конфиг"


# ── links_put: повтор и снятие ───────────────────────────────────────────────
def test_a_repeated_slots_keeps_keys_ports_and_nets(rig):
    asks = [ask(1), ask(2)]
    first = rig.zone.links_put(asks)
    again = rig.zone.links_put(asks)
    assert _by_slot(again) == _by_slot(first), "повтор slots сменил ключ, порт или /30 стороны"
    assert set(rig.zone.sides()) == set(again), "чтение сторон разошлось с ответом slots_ok"


def test_a_repeated_slots_writes_no_new_config(rig):
    """Повтор тех же просьб ничего не меняет: конфиг тот же (служба хоста отвечает «уже лежит»)."""
    asks = [ask(1)]
    rig.zone.links_put(asks)
    confs = [c["conf"] for c in rig.calls("link_put")]
    rig.set("link_put", False)
    rig.zone.links_put(asks)
    later = [c["conf"] for c in rig.calls("link_put")][len(confs):]
    assert all(c == confs[0] for c in later), "повтор просьбы положил другой конфиг"
    assert not rig.calls("link_del"), "повтор просьбы снял сторону"


def test_a_slot_missing_from_the_list_loses_its_side(rig):
    rig.zone.links_put([ask(1), ask(2)])
    left = rig.zone.links_put([ask(1)])
    assert [s.slot for s in left] == [1]
    assert [c["iface"] for c in rig.calls("link_del")] == [side_iface(2)], "снята не та сторона"
    assert [s.slot for s in rig.zone.sides()] == [1]


def test_a_side_already_gone_on_the_host_is_not_a_failure(rig):
    rig.zone.links_put([ask(1), ask(2)])
    rig.set("link_del", False)
    assert [s.slot for s in rig.zone.links_put([ask(1)])] == [1]
    assert [s.slot for s in rig.zone.sides()] == [1]


def test_a_new_gateway_key_for_a_slot_rewrites_the_config_with_it(rig):
    """Шлюз основы сменил ключ — его сторона в зоне идёт с новым пиром, своя половина прежняя."""
    first = rig.zone.links_put([ask(1)])[0]
    new = ask(1)
    again = rig.zone.links_put([new])[0]
    assert (again.pub, again.port, again.cidr) == (first.pub, first.port, first.cidr)
    assert _lines(rig.calls("link_put")[-1]["conf"], "Peer", "PublicKey") == [new.pub]


def test_sides_survive_a_restart(rig):
    """Параметры сторон — `rsv_guest_links` одной записью: после перезапуска агента — те же стороны."""
    first = rig.zone.links_put([ask(1), ask(2)])
    rig.rebuild()
    assert set(rig.zone.sides()) == set(first), "стороны линков потеряны с перезапуском"


def test_the_side_psk_is_the_gateway_psk_and_none_without_a_side(rig):
    """Ключ гостевого канала считается от PSK стороны: зона отдаёт его по слоту, без стороны — `None`; PSK нового
    слова шлюза заменяет прежний, перезапуск его не теряет."""
    a, b = ask(1), ask(1)
    rig.zone.links_put([a])
    assert rig.zone.side_psk(1) == a.psk and rig.zone.side_psk(2) is None
    rig.zone.links_put([b])
    rig.rebuild()
    assert rig.zone.side_psk(1) == b.psk
    rig.zone.links_put([])
    assert rig.zone.side_psk(1) is None


def test_no_asks_no_sides(rig):
    assert rig.zone.sides() == ()
    assert rig.zone.links_put([]) == ()
    assert rig.zone.link_ports() == ()


def test_link_ports_are_the_ports_of_the_sides(rig):
    sides = rig.zone.links_put([ask(1), ask(3)])
    assert sorted(rig.zone.link_ports()) == sorted(s.port for s in sides)
    rig.zone.links_put([ask(3)])
    assert list(rig.zone.link_ports()) == [s.port for s in sides if s.slot == 3], "порт снятой стороны остался открытым"


# ── link_rx ──────────────────────────────────────────────────────────────────
def test_link_rx_sums_the_peers_of_the_side_inside_the_zone(rig):
    rig.zone.links_put([ask(1)])
    rig.set("iface_show", (_peer(100), _peer(23)))
    assert rig.zone.link_rx(1) == 123
    assert rig.calls("iface_show")[-1]["iface"] == side_iface(1)


def test_a_silent_side_is_zero_and_a_missing_side_is_none(rig):
    rig.zone.links_put([ask(1)])
    rig.set("iface_show", (_peer(0),))
    assert rig.zone.link_rx(1) == 0, "приём ноль прочитан как «не узнать»"
    calls = len(rig.calls("iface_show"))
    assert rig.zone.link_rx(5) is None, "у слота без стороны — число"
    assert len(rig.calls("iface_show")) == calls, "за стороной, которой нет, сходили к службе хоста"


def test_an_unread_side_is_none_never_zero(rig):
    rig.zone.links_put([ask(1)])
    rig.fail("iface_show", refusal("iface_show", "failed"))
    assert rig.zone.link_rx(1) is None, "непрочитанный счётчик стал нулём — бот резерва видит тишину шлюза"


# ── shell_ensure ─────────────────────────────────────────────────────────────
def test_no_sides_no_shell(rig):
    assert rig.zone.shell_ensure() is False
    assert not rig.calls("shell")


def test_the_shell_is_raised_again_when_its_namespace_is_gone(rig):
    rig.zone.links_put([ask(1)])
    before = len(rig.calls("shell"))
    rig.set("live", ZoneLive(zone=False, tg=False, store=False, guest=False, rep=False))
    assert rig.zone.shell_ensure() is True
    assert len(rig.calls("shell")) == before + 1, "после перезагрузки хоста оболочка не поднята заново"


def test_the_shell_is_left_alone_while_its_namespace_exists(rig):
    rig.zone.links_put([ask(1)])
    before = len(rig.calls("shell"))
    rig.set("live", ZoneLive(zone=True, tg=True, store=False, guest=False, rep=False))
    assert rig.zone.shell_ensure() is True
    assert len(rig.calls("shell")) == before, "стоящую оболочку поднимают на каждом такте"


def test_a_failing_shell_is_false_and_does_not_raise(rig):
    rig.zone.links_put([ask(1)])
    rig.set("live", ZoneLive(zone=False, tg=False, store=False, guest=False, rep=False))
    rig.fail("shell", ZoneRefused("refused", "netns"))
    assert rig.zone.shell_ensure() is False


# ── clone_count ──────────────────────────────────────────────────────────────
def test_clone_counters_are_the_sum_over_all_clones(rig):
    rig.set("state", zone_state(phase="serving", zone=True, iface="awg0", ifaces=("awg0", "awg1"), ports=(1, 2)))
    by_iface = {"awg0": (_peer(100, 10), _peer(1, 2)), "awg1": (_peer(1000, 300),)}
    rig.set_with("iface_show", lambda iface: by_iface[iface])
    assert rig.zone.clone_count() == CloneCount(rx=1101, tx=312)
    assert sorted({c["iface"] for c in rig.calls("iface_show")}) == ["awg0", "awg1"]


def test_without_clones_there_are_no_counters_and_nothing_is_asked(rig):
    rig.set("state", zone_state(phase="", zone=True))
    assert rig.zone.clone_count() is None
    assert not rig.calls("iface_show"), "за клонами, которых нет, сходили к службе хоста"


def test_one_unread_clone_gives_no_counters_rather_than_a_half(rig):
    rig.set("state", zone_state(phase="serving", zone=True, iface="awg0", ifaces=("awg0", "awg1"), ports=(1, 2)))

    def show(iface):
        if iface == "awg1":
            raise refusal("iface_show", "failed")
        return (_peer(100),)
    rig.set_with("iface_show", show)
    assert rig.zone.clone_count() is None, "половина суммы посчитается приростом трафика"


def test_an_unread_state_gives_no_clone_counters(rig):
    rig.fail("state", refusal("state", "failed", "read"))
    assert rig.zone.clone_count() is None


def test_quorum_probe_peers_are_not_user_traffic(rig):
    """Пир-зонд кворума (первый адрес `AllowedIPs` в блоке зондов) — не пользователь: в сумму клонов не идёт."""
    rig.set("state", zone_state(phase="serving", zone=True, iface="awg0", ifaces=("awg0",), ports=(1,)))
    probe = replace(_peer(5000, 6000), allowed=("169.254.88.7/32",))
    user = replace(_peer(100, 10), allowed=("10.8.0.2/32",))
    rig.set("iface_show", (user, probe))
    assert rig.zone.clone_count() == CloneCount(rx=100, tx=10)


def test_without_ifaces_the_single_clone_iface_is_counted(rig):
    rig.set("state", zone_state(phase="serving", zone=True, iface="awg0", ifaces=(), ports=(1,)))
    rig.set("iface_show", (_peer(7, 8),))
    assert rig.zone.clone_count() == CloneCount(rx=7, tx=8)
    assert [c["iface"] for c in rig.calls("iface_show")] == ["awg0"]


# ── порт новой стороны: мимо слушающих на хосте, предел попыток ──────────────
SPAN = PORT_HI - PORT_LO


def _rand_ports(rig: M.Rig, offsets: list[int]) -> list[int]:
    """Шов случайности: выборки порта (`rand(PORT_HI - PORT_LO)`) — по порядку `offsets` (последний повторяется),
    прочие выборки — 0. Ответ — журнал выборок порта."""
    drawn: list[int] = []

    def rand(n: int) -> int:
        if n != SPAN:
            return 0
        drawn.append(offsets[min(len(drawn), len(offsets) - 1)])
        return drawn[-1]
    rig.rand = rand
    rig.rebuild()
    return drawn


def _head(name: str, port: int) -> Head:
    return Head(name=name, port=port, table_off=True, joining=False, addrs=())     # type: ignore[arg-type]


def test_a_new_side_takes_a_port_past_the_ones_the_host_listens(rig):
    """Порты всех конфигов каталога AWG (`peers.heads`) и порт сервера из конфига и из настройки установки
    (`peers.ifaces`) — заняты: сторона на них не встанет."""
    rig.peers.reset("heads").answer("heads", [_head("awglink", PORT_LO + 5)])
    server = Iface(name="awg0", role="main", subnet="10.8.0.0/24", port=PORT_LO + 6,   # type: ignore[arg-type]
                   declared=PORT_LO + 7)                                                # type: ignore[arg-type]
    rig.peers.reset("ifaces").answer("ifaces", [server])
    _rand_ports(rig, [5, 6, 7, 8])
    (side,) = rig.zone.links_put([ask(1)])
    assert side.port == PORT_LO + 8, "сторона заняла порт, который уже слушает хост"


def test_no_free_port_within_the_tries_refuses_the_whole_word(rig):
    rig.peers.reset("heads").answer("heads", [_head("awgpair", PORT_LO + 5)])
    drawn = _rand_ports(rig, [5])
    with pytest.raises(Exception):
        rig.zone.links_put([ask(1)])
    assert len(drawn) == PORT_TRIES, "порт искали не до предела попыток"
    assert rig.zone.sides() == () and not rig.calls("link_put"), "слово без порта принято частью"


def test_unread_listening_ports_refuse_the_word_rather_than_guess(rig):
    """Не узнать занятые порты — не брать порт наугад: слово не принято, сторон нет."""
    rig.peers.reset("heads").refuse("heads", "failed", {"why": "read"})
    with pytest.raises(Exception):
        rig.zone.links_put([ask(1)])
    assert rig.zone.sides() == ()


def test_a_shell_raised_again_rebuilds_the_firewall(rig):
    rig.zone.links_put([ask(1)])
    syncs = len(rig.firewall.calls_of("sync"))
    rig.set("live", ZoneLive(zone=True, tg=True, store=False, guest=False, rep=False))
    rig.zone.shell_ensure()
    assert len(rig.firewall.calls_of("sync")) == syncs, "стоящая оболочка перерисовала таблицу"
    rig.set("live", ZoneLive(zone=False, tg=False, store=False, guest=False, rep=False))
    rig.zone.shell_ensure()
    assert len(rig.firewall.calls_of("sync")) == syncs + 1, "оболочка поднята заново, а разделы зоны не в таблице"


def test_an_unread_live_zone_raises_nothing(rig):
    """`live` не прочитана — не узнать, есть ли пространство: ничего не поднимать."""
    rig.zone.links_put([ask(1)])
    before = len(rig.calls("shell"))
    rig.fail("live", refusal("live", "unavailable", "connect"))
    assert rig.zone.shell_ensure() is False
    assert len(rig.calls("shell")) == before
