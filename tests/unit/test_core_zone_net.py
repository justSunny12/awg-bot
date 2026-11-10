"""core/zone — интерфейсы внутри пространства зоны: счётчики пиров
(`zone.iface_show`) и снятие стороны линка слота (`zone.link_del`).

Хост — подставной (`FakeHost`), пространство зоны — `ZoneNet`: интерфейсы с
пирами в памяти, состояние зоны — файлом хоста.

Цена ошибки:
- «не прочитан» принят за «пиров нет» — живость шлюза видит ноль и объявляет
  его мёртвым, учёт трафика теряет месяц или удваивает его;
- чтением опрошен интерфейс не из зоны, действием снят клон или veth —
  пользователи основы без VPN, гость без сети;
- закрытый ключ клона (первая строка дампа) в отказе — он в журнале агента;
- «стороны линка нет» принято за отказ — удаление пары шумит и встаёт;
  несъехавший интерфейс принят за снятый — порт занят, слот не переиздать;
- срок программы длиннее класса чтения — такт получает голый `timeout`.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from awgbot.common import timeouts
from awgbot.core.os.host import Done
from awgbot.core.os.jobs import Jobs
from awgbot.core.zone import api as zone_api
from awgbot.core.zone import net as N
from awgbot.core.zone import ops as Z
from awgbot.core.zone.ops import Zone
from awgbot.proto.client import remote
from awgbot.proto.errors import ApiError, RemoteError
from awgbot.proto.ops import kind_of, ops_of, time_ms
from awgbot.proto.transport.inproc import InProc
from tests.corekit import SCRIPTS, FakeHost, File, ZoneNet, core_over, wgkey

pytestmark = pytest.mark.unit

PRIV = wgkey("PRIV")
HOST_TIMEOUT = ApiError("failed", {"cmd": "ip", "why": "timeout", "tail": f"{PRIV}\t(none)\t51820\toff"})


def _show(iface):
    return ("ip", "netns", "exec", Z.ZONE, "awg", "show", iface, "dump")


class Env:
    def __init__(self, **kw):
        self.host = FakeHost(scripts=(SCRIPTS,), **kw)
        self.net = ZoneNet(self.host)
        self.zone = Zone(self.host, Jobs(), scripts=SCRIPTS, links_dir="/var/lib/awg-test/links", state=Path("/var/lib/awg-core"))

    def refusal(self, call, *args):
        with pytest.raises(ApiError) as ei:
            call(*args)
        assert PRIV[:12] not in repr(ei.value.data), ei.value.data
        return ei.value


@pytest.fixture
def env():
    return Env()


# ── договор и сроки ──────────────────────────────────────────────────────────

def test_the_read_fits_the_read_class_and_the_removal_is_an_action():
    ops = ops_of(zone_api.Api, "zone")
    assert kind_of(ops["iface_show"]) == "read" and time_ms(ops["iface_show"]) == timeouts.CLASS_MS["read"]
    assert kind_of(ops["link_del"]) == "act" and time_ms(ops["link_del"]) == timeouts.CLASS_MS["apply"]
    assert 0 < N.SHOW_S < timeouts.LOCAL_READ, "программе — меньше класса: отказ успевает уйти ответом"
    assert N.DEL_S + N.SHOW_S < timeouts.LOCAL_APPLY


# ── iface_show ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize("link", ["awglink", "awglink2", "awglink15"])
def test_a_slot_link_is_read_inside_the_zone(env, link):
    env.net.put(link, ("GW", "0.0.0.0/0", 700, 900))
    (peer,) = env.zone.iface_show(link)
    assert (peer.pub, peer.rx, peer.tx, peer.allowed) == (wgkey("GW"), 700, 900, ("0.0.0.0/0",))
    (run,) = [e for e in env.host.events if e.kind == "run"]
    assert run.argv == _show(link) and run.timeout == N.SHOW_S and run.env == {} and run.stdin is None


def test_a_clone_named_in_the_zone_state_is_read_with_all_its_peers(env):
    env.net.clones("awg0", "awg1").put("awg0", ("U1", "10.8.1.2/32", 100, 200), ("Q4", "169.254.88.4/32", 5, 6),
                                       ("U2", "10.8.1.3/32", 0, 0, 0))
    peers = env.zone.iface_show("awg0")
    assert [(p.pub[:2], p.rx, p.tx, p.handshake) for p in peers] == [("U1", 100, 200, 1800000000), ("Q4", 5, 6, 1800000000),
                                                                      ("U2", 0, 0, None)]
    e = env.refusal(env.zone.iface_show, "awg1")
    assert e.name == "failed", "второй клон назван в состоянии — имя принято, а интерфейса ещё нет"


def test_the_previous_state_with_a_single_clone_names_it(env):
    env.host.files[env.net.state_path] = File(b'{"phase": "serving", "iface": "awg0"}', 0o644)
    env.net.put("awg0", ("U1", "10.8.1.2/32", 1, 2))
    assert len(env.zone.iface_show("awg0")) == 1


@pytest.mark.parametrize("iface", ["awg0", "awg9", "lo", "veth-g", "eth0", "all", "interfaces", "awglink1", "awglink0",
                                   "awglink100", "awglinkx", "awgpair"])
def test_a_name_that_does_not_live_in_the_zone_is_refused_before_the_program(env, iface):
    env.net.clones("awg1", "all")                        # `all` и в состоянии — слово программы, а не имя
    e = env.refusal(env.zone.iface_show, iface)
    assert (e.name, e.data) == ("invalid", {"path": "iface", "why": "unknown"}) and env.host.events == []


@pytest.mark.parametrize("state", [None, b"", b"{", b"[]", b'{"ifaces": 5}', b'{"ifaces": "aw g0; reboot"}'])
def test_a_missing_or_broken_state_names_no_clones(env, state):
    if state is not None:
        env.host.files[env.net.state_path] = File(state, 0o644)
    e = env.refusal(env.zone.iface_show, "awg0")
    assert e.name == "invalid" and env.host.events == []


def test_an_interface_absent_in_the_zone_is_a_refusal_not_an_empty_answer(env):
    """Клон ещё не поднят, сторона линка снята, самой зоны нет — счётчик не
    прочитан; пустой ответ читался бы как «пиров нет» и «ноль байт»."""
    env.net.clones("awg0")
    for iface in ("awg0", "awglink"):
        e = env.refusal(env.zone.iface_show, iface)
        assert (e.name, e.data.get("cmd"), e.data.get("code")) == ("failed", "awg", 1), e.data


def test_a_refusal_never_carries_the_dump(env):
    env.net.fail = Done(1, f"{PRIV}\t(none)\t51820\toff\n", f"Line unrecognized: PrivateKey = {PRIV}\n")
    e = env.refusal(env.zone.iface_show, "awglink")
    assert "<key>" in e.data["tail"]


@pytest.mark.parametrize("answer, name, why", [(HOST_TIMEOUT, "failed", "timeout"),
                                               (ApiError("unavailable", {"cmd": "ip"}), "unavailable", None)],
                         ids=["hang", "no-ip"])
def test_a_hung_or_missing_program_is_a_refusal_without_the_tail(env, answer, name, why):
    env.net.fail = answer
    e = env.refusal(env.zone.iface_show, "awglink")
    assert (e.name, e.data.get("why")) == (name, why) and "tail" not in e.data


def test_an_interface_without_peers_is_an_empty_answer(env):
    env.net.put("awglink")
    assert env.zone.iface_show("awglink") == ()


# ── link_del ─────────────────────────────────────────────────────────────────

def test_the_slot_link_side_is_removed_inside_the_zone(env):
    env.net.put("awglink2", ("GW", "0.0.0.0/0", 1, 2))
    assert env.zone.link_del("awglink2") is True
    (run,) = [e for e in env.host.events if e.kind == "run"]
    assert run.argv == ("ip", "-n", Z.ZONE, "link", "del", "awglink2") and run.timeout == N.DEL_S
    assert env.net.deleted == ["awglink2"]


def test_a_side_that_is_not_there_is_false_not_a_refusal(env):
    assert env.zone.link_del("awglink") is False
    assert [e.argv[3:5] for e in env.host.events] == [("link", "del"), ("link", "show")]


def test_a_side_that_stays_is_a_refusal(env):
    env.net.put("awglink", ("GW", "0.0.0.0/0", 1, 2))
    env.net.stuck.add("awglink")
    e = env.refusal(env.zone.link_del, "awglink")
    assert (e.name, e.data.get("cmd"), e.data.get("why"), e.data.get("code")) == ("failed", "ip", "link_del", 2)
    assert "busy" in e.data["tail"]


@pytest.mark.parametrize("answer, name", [(ApiError("failed", {"cmd": "ip", "why": "timeout", "tail": ""}), "failed"),
                                          (ApiError("unavailable", {"cmd": "ip"}), "unavailable")], ids=["hang", "no-ip"])
def test_a_hung_or_missing_program_refuses_the_removal(env, answer, name):
    env.net.fail = answer
    assert env.refusal(env.zone.link_del, "awglink").name == name


@pytest.mark.parametrize("iface", ["awg0", "veth-g", "lo", "all", "awglink1", "awglink0", "awglink100", "awgpair",
                                   "awglink2 "])
def test_only_a_slot_link_name_may_be_removed(env, iface):
    """Клон из состояния зоны читать можно, снимать — нет: его снимает скрипт
    зоны вместе с маршрутами и таблицей."""
    env.net.clones("awg0").put("awg0", ("U1", "10.8.1.2/32", 1, 2))
    e = env.refusal(env.zone.link_del, iface)
    assert (e.name, e.data) == ("invalid", {"path": "iface", "why": "shape"}) and env.host.events == []
    assert "awg0" in env.net.peers


# ── провод ───────────────────────────────────────────────────────────────────

def test_both_operations_over_the_wire(tmp_path):
    host = FakeHost(scripts=(SCRIPTS,))
    net = ZoneNet(host).put("awglink", ("GW", "0.0.0.0/0", 700, 900))
    built = core_over(host, str(tmp_path / "desired"), scripts=SCRIPTS)
    ip = InProc(built.dispatcher, client="agent", part="agent", via="core")
    ip.hello()
    zone = remote(zone_api.Api, "zone", ip)
    assert [(p.rx, p.tx) for p in zone.iface_show("awglink")] == [(700, 900)]
    assert zone.link_del("awglink") is True and zone.link_del("awglink") is False
    with pytest.raises(RemoteError) as ei:
        zone.iface_show("awglink")
    assert ei.value.name == "failed" and net.deleted == ["awglink"]
    with pytest.raises((ValueError, RemoteError)):
        zone.link_del("awglink; reboot")
