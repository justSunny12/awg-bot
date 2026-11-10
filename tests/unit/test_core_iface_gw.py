"""core/iface — чтения хоста шлюза: имена интерфейсов в ядре, рукопожатия,
адреса всех интерфейсов, адрес второй стороны пира на живом интерфейсе; провод
и фасад агента `infra/gwguard` (хендшейк, состояние и перезапуск линка,
автодетект аплинка) поверх них.

Хост — подставной (`tests/corekit.py`: `FakeHost`, `Awg`): проверяется, какие
программы позваны и с какими аргументами и что вернулось клиенту.

Цена ошибки:
- разовый сбой `awg show` прочитан как «интерфейса нет» — монитор шлюза
  объявляет линк или аплинк мёртвым, считает окно аварии и ставит запасной
  конфиг без нужды; обратное — опущенный интерфейс назван «живым, без
  рукопожатия», и авария не замечается;
- слова `all`/`interfaces` ушли программе именем — `awg show all …` печатает
  все интерфейсы хоста вместе с закрытыми ключами;
- адрес второй стороны не по форме ушёл в `awg set` — аргумент программы от
  root собран из того, что прислали; закрытый ключ в отказе — в журнале агента
  и в чате администратора;
- интерфейс локальной сети найден не тот (мост docker, сам линк) — фиды и
  обвязка локальной сети встают не на тот интерфейс;
- гостевой экземпляр дошёл до core — граница песочницы резерва снята.
"""
from __future__ import annotations

import json
import time

import pytest

from awgbot.common import config
from awgbot.core.iface import api as iface_api
from awgbot.core.iface.model import ENDPOINT, LINKS, Handshake, LinkAddrs
from awgbot.core.iface.ops import READ_S
from awgbot.core.os.host import Done
from awgbot.proto.client import remote
from awgbot.proto.errors import ApiError, RemoteError
from awgbot.proto.ops import kind_of, ops_of
from awgbot.proto.transport.inproc import InProc
from awgbot.util import wgkeys
from tests.corekit import Awg, FakeHost, core_over, wgkey

pytestmark = pytest.mark.unit

PRIV = wgkey("DUMMYPRIV")                  # «закрытый ключ» интерфейса: в отказ не попадает ни куском
PEER = wgkey("DUMMYPEER")
PEER2 = wgkey("DUMMYPEERB")
CONF = (f"[Interface]\nPrivateKey = {PRIV}\nAddress = 10.99.99.2/30\n\n"
        f"[Peer]\nPublicKey = {PEER}\nEndpoint = vps.example.org:51821\nAllowedIPs = 10.99.99.0/30\n")
NAMES = ("awg", "show", "interfaces")
ADDRS = ("ip", "-j", "-4", "addr", "show")


def _hs(iface):
    return ("awg", "show", iface, "latest-handshakes")


def _link(iface):
    return ("ip", "link", "show", "dev", iface)


class Env:
    """Core над подставным хостом и клиент класса `agent`; конфиг awglink — на
    диске (для `peer_endpoint_live`), рукопожатия ему не нужны."""

    def __init__(self):
        self.host = FakeHost()
        self.awg = Awg(self.host).put("awglink", CONF)
        self.core = core_over(self.host)
        self.stub = self.client()

    def client(self, cls="agent"):
        self.ip = InProc(self.core.dispatcher, client=cls, part=cls, via="core")
        self.ip.hello()
        return remote(iface_api.Api, "iface", self.ip)

    def refusal(self, call, *args):
        with pytest.raises(RemoteError) as ei:
            call(*args)
        return ei.value


@pytest.fixture
def env():
    return Env()


def test_the_new_reads_are_reads_and_the_endpoint_is_an_act():
    """Чтения идут классом «чтение» (короткий срок, без замка), правка адреса
    второй стороны — действием: её не повторяют молча на обрыве."""
    ops = ops_of(iface_api.Api, "iface")
    assert {n: kind_of(ops[n]) for n in ("names", "handshake", "addrs_all", "peer_endpoint_live")} == {
        "names": "read", "handshake": "read", "addrs_all": "read", "peer_endpoint_live": "act"}


# ── names ────────────────────────────────────────────────────────────────────

def test_names_are_the_interfaces_in_the_kernel(env):
    env.host.on(NAMES, Done(0, "awg0 awglink\nawgrsv\n", ""))
    assert env.stub.names() == ("awg0", "awglink", "awgrsv")
    assert env.host.commands() == [NAMES], env.host.commands()


def test_names_out_of_shape_are_skipped_not_passed_on(env):
    """Имя, которое не годится аргументом команды, агенту не отдаётся: он
    подставил бы его в следующий вопрос core и получил бы отказ на каждом тике."""
    env.host.on(NAMES, Done(0, f"awg0 -x {'a' * 16} awg1\n", ""))
    assert env.stub.names() == ("awg0", "awg1")


def test_no_interfaces_is_an_empty_answer(env):
    env.host.on(NAMES, Done(0, "\n", ""))
    assert env.stub.names() == ()


@pytest.mark.parametrize("answer, word", [
    (ApiError("unavailable", {"cmd": "awg"}), "unavailable"),
    (Done(1, "", "Unable to access interface: Operation not permitted"), "failed"),
])
def test_names_without_the_program_or_with_its_refusal_is_a_refusal(env, answer, word):
    """«Не узнать» — отказ, а не пустой список: пустой список агент принял бы
    за «интерфейсов нет» и автодетект аплинка вернул бы пусто."""
    env.host.on(NAMES, answer)
    assert env.refusal(env.stub.names).name == word


# ── handshake ────────────────────────────────────────────────────────────────

def test_handshake_is_the_latest_of_all_peers_in_one_question(env):
    env.host.on(_hs("awgrsv"), Done(0, f"{PEER}\t1762400000\n{PEER2}\t1762400500\n", ""))
    assert env.stub.handshake("awgrsv") == Handshake(True, 1762400500)
    assert env.host.commands() == [_hs("awgrsv")], "рукопожатие спрашивают одним вопросом"


def test_handshake_needs_no_config_on_disk(env):
    """Линк к резерву держит конфиг в своём каталоге, не в каталоге AWG: core
    спрашивает ядро, а не файл."""
    assert not env.host.exists(env.awg.path("awgrsv"))
    env.host.on(_hs("awgrsv"), Done(0, f"{PEER}\t1762400000\n", ""))
    assert env.stub.handshake("awgrsv") == Handshake(True, 1762400000)


@pytest.mark.parametrize("out", ["", f"{PEER}\t0\n", f"{PEER}\t0\n{PEER2}\t0\n", "garbage\n"])
def test_a_peer_that_never_answered_is_present_without_a_time(env, out):
    """Интерфейс есть, пир ни разу не ответил — «никогда», не «мёртв» и не сбой."""
    env.host.on(_hs("awg0"), Done(0, out, ""))
    assert env.stub.handshake("awg0") == Handshake(True, None)


def test_a_missing_interface_is_absent(env):
    env.host.on(_hs("awg9"), Done(1, "", "Unable to access interface: No such device"))
    env.host.on(_link("awg9"), Done(1, "", 'Device "awg9" does not exist.'))
    assert env.stub.handshake("awg9") == Handshake(False, None)
    assert env.host.commands() == [_hs("awg9"), _link("awg9")], env.host.commands()


def test_a_one_off_failure_on_a_present_interface_is_failed_not_absent(env):
    """Разовый сбой программы под нагрузкой — `failed`: монитор шлюза
    отличает «не узнать» от «интерфейса нет» и не считает окно аварии."""
    env.host.on(_hs("awg0"), Done(1, "", "Unable to access interface: Resource temporarily unavailable"))
    env.host.on(_link("awg0"), Done(0, "5: awg0: <POINTOPOINT,UP> mtu 1420\n", ""))
    e = env.refusal(env.stub.handshake, "awg0")
    assert (e.name, e.data.get("cmd"), e.data.get("code")) == ("failed", "awg", 1), e.data
    assert "temporarily" in e.data.get("tail", ""), e.data


@pytest.mark.parametrize("word", ["all", "interfaces"])
def test_all_and_interfaces_are_not_names(env, word):
    """`awg show all …` печатает все интерфейсы хоста — с их закрытыми ключами."""
    e = env.refusal(env.stub.handshake, word)
    assert (e.name, e.data.get("why")) == ("invalid", "unknown"), e.data
    assert env.host.commands() == [], "слово ушло программе"


@pytest.mark.parametrize("name", ["-x", "", "a" * 16, "awg 0", "../awg0"])
def test_a_bad_name_never_reaches_the_host(env, name):
    for method, params, call in (("iface.handshake", {"iface": name}, lambda: env.stub.handshake(name)),
                                 ("iface.peer_endpoint_live", {"iface": name, "pub": PEER, "endpoint": "1.2.3.4:5"},
                                  lambda: env.stub.peer_endpoint_live(name, PEER, "1.2.3.4:5"))):
        with pytest.raises(ValueError):
            call()
        with pytest.raises(RemoteError) as ei:
            env.ip.call(method, params)
        assert ei.value.name == "invalid", (method, ei.value)
    assert env.host.events == [], env.host.commands()


def test_reads_run_inside_the_read_class(env):
    env.host.on(_hs("awg0"), Done(1, "", "boom"))
    env.host.on(_link("awg0"), Done(1, "", "no"))
    env.stub.handshake("awg0")
    env.host.on(NAMES, Done(0, "awg0\n", ""))
    env.stub.names()
    env.stub.addrs_all()
    assert {e.timeout for e in env.host.events} == {READ_S}, [e.timeout for e in env.host.events]


# ── addrs_all ────────────────────────────────────────────────────────────────

def _addr_doc(*links):
    return json.dumps([{"ifindex": i + 1, "ifname": name,
                        "addr_info": [{"family": fam, "local": loc, "prefixlen": ln} for fam, loc, ln in addrs]}
                       for i, (name, addrs) in enumerate(links)])


def test_addrs_all_gives_every_interface_with_its_v4_addresses(env):
    env.host.on(ADDRS, Done(0, _addr_doc(("lo", [("inet", "127.0.0.1", 8)]),
                                         ("br0", [("inet", "192.168.68.222", 24), ("inet6", "fe80::1", 64)]),
                                         ("wlan0", []),
                                         ("awglink", [("inet", "10.99.99.2", 30), ("inet", "169.254.88.1", 26)])), ""))
    assert env.stub.addrs_all() == (
        LinkAddrs("lo", ("127.0.0.1/8",)), LinkAddrs("br0", ("192.168.68.222/24",)), LinkAddrs("wlan0", ()),
        LinkAddrs("awglink", ("10.99.99.2/30", "169.254.88.1/26")))
    assert env.host.commands() == [ADDRS], "все интерфейсы — одним вопросом, без имени"


def test_addrs_all_skips_names_and_addresses_out_of_shape(env):
    env.host.on(ADDRS, Done(0, json.dumps([
        {"ifname": "-evil", "addr_info": [{"family": "inet", "local": "10.0.0.1", "prefixlen": 24}]},
        {"ifname": "eth0", "addr_info": [{"family": "inet", "local": "garbage", "prefixlen": 24},
                                         {"family": "inet", "local": "10.0.0.2", "prefixlen": 99},
                                         {"family": "inet", "local": "10.0.0.3", "prefixlen": 24}]},
        "not-a-link", {"addr_info": []}]), ""))
    assert env.stub.addrs_all() == (LinkAddrs("eth0", ("10.0.0.3/24",)),)


def test_addrs_all_is_cut_at_the_contract_limit(env):
    env.host.on(ADDRS, Done(0, _addr_doc(*((f"veth{i}", []) for i in range(LINKS + 5))), ""))
    got = env.stub.addrs_all()
    assert len(got) == LINKS and got[0].name == "veth0" and got[-1].name == f"veth{LINKS - 1}", len(got)


@pytest.mark.parametrize("answer, word, why", [
    (Done(0, "7: eth0 inet 10.0.0.2/24", ""), "failed", "output"),
    (Done(1, "", "Cannot open netlink socket"), "failed", None),
    (ApiError("unavailable", {"cmd": "ip"}), "unavailable", None),
])
def test_addrs_all_that_cannot_be_read_is_a_refusal_not_no_interfaces(env, answer, word, why):
    """«Не прочиталось» — отказ: пустой список агент принял бы за «интерфейса
    локальной сети нет» и снял бы обвязку локальной сети."""
    env.host.on(ADDRS, answer)
    e = env.refusal(env.stub.addrs_all)
    assert e.name == word and e.data.get("why") == why, e.data


def test_live_addrs_of_one_interface_still_read_the_same_way(env):
    env.host.on(ADDRS + ("dev", "awglink"), Done(0, _addr_doc(("awglink", [("inet", "10.99.99.2", 30),
                                                                           ("inet6", "fd00::2", 64)])), ""))
    assert env.stub.live_addrs("awglink") == ("10.99.99.2/30",)


# ── peer_endpoint_live ───────────────────────────────────────────────────────

def _set(iface, ep, pub=PEER):
    return ("awg", "set", iface, "peer", pub, "endpoint", ep)


@pytest.mark.parametrize("ep", ["203.0.113.7:51821", "vps.example.org:51821", "[2001:db8::7]:51821", "a:1"])
def test_endpoint_goes_to_the_live_interface_and_not_to_the_config(env, ep):
    env.stub.peer_endpoint_live("awglink", PEER, ep)
    assert env.host.commands() == [_set("awglink", ep)], env.host.commands()
    assert env.awg.text("awglink") == CONF and [e for e in env.host.events if e.kind == "write"] == [], (
        "адрес второй стороны записан в конфиг — при следующем подъёме ушёл бы с ним")


@pytest.mark.parametrize("ep", ["203.0.113.7", "203.0.113.7:0", "203.0.113.7:051821", ":51821",
                                "-x:51821", "a b:51821", "host:51821 extra", "2001:db8::7:51821",
                                "[2001:db8::7]", "host:5182100", "host:65536", "host;id:51821", "host:51821\n"])
def test_an_endpoint_out_of_shape_is_invalid_before_the_program(env, ep):
    """Форма — `хост:порт` или `[адрес6]:порт`, порт 1…65535 без нуля в начале;
    всё прочее — `invalid` до программы (`awg set` такой порт тоже отверг бы,
    но отказ формы дешевле и без запуска)."""
    e = env.refusal(env.stub.peer_endpoint_live, "awglink", PEER, ep)
    assert (e.name, e.data.get("path"), e.data.get("why")) == ("invalid", "endpoint", "shape"), e.data
    assert env.host.commands() == [], f"{ep!r} ушло программе"


def test_an_endpoint_longer_than_the_contract_is_refused_by_the_codec(env):
    ep = "a" * (ENDPOINT - 5) + ".org:1"
    assert len(ep) == ENDPOINT + 1
    with pytest.raises(ValueError):
        env.stub.peer_endpoint_live("awglink", PEER, ep)
    with pytest.raises(RemoteError) as ei:
        env.ip.call("iface.peer_endpoint_live", {"iface": "awglink", "pub": PEER, "endpoint": ep})
    assert ei.value.name == "invalid", ei.value
    assert env.host.events == []


def test_an_interface_without_its_config_is_unknown(env):
    """Без своего конфига core интерфейс не правит: иначе любое имя по форме
    (и чужой интерфейс хоста) получало бы адрес второй стороны от агента."""
    e = env.refusal(env.stub.peer_endpoint_live, "awg9", PEER, "203.0.113.7:51821")
    assert (e.name, e.data.get("why")) == ("invalid", "unknown"), e.data
    assert env.host.commands() == []


def test_a_program_refusal_is_failed_without_any_key(env):
    env.host.on(("awg", "set"), Done(1, "", f"Unable to modify interface: No such device\nPrivateKey = {PRIV}\n"))
    e = env.refusal(env.stub.peer_endpoint_live, "awglink", PEER, "203.0.113.7:51821")
    assert (e.name, e.data.get("cmd"), e.data.get("code")) == ("failed", "awg", 1), e.data
    assert PRIV[:20] not in repr(e.data) and "No such device" in e.data.get("tail", ""), e.data


def test_a_repeat_sets_the_same_endpoint_again_harmlessly(env):
    env.stub.peer_endpoint_live("awglink", PEER, "203.0.113.7:51821")
    env.stub.peer_endpoint_live("awglink", PEER, "203.0.113.7:51821")
    assert env.host.commands() == [_set("awglink", "203.0.113.7:51821")] * 2


@pytest.mark.parametrize("cls", ["guest", "cli", "open"])
@pytest.mark.parametrize("method, params", [
    ("iface.names", {}), ("iface.handshake", {"iface": "awg0"}), ("iface.addrs_all", {}),
    ("iface.peer_endpoint_live", {"iface": "awglink", "pub": PEER, "endpoint": "203.0.113.7:51821"}),
])
def test_other_classes_have_none_of_these_operations(env, cls, method, params):
    env.client(cls)
    with pytest.raises(RemoteError) as ei:
        env.ip.call(method, params)
    assert ei.value.name == "unknown_op", ei.value
    assert env.host.events == []


# ── фасад агента: gwguard поверх core ────────────────────────────────────────

@pytest.fixture
def gw(core_inproc, monkeypatch):
    monkeypatch.setattr(config, "GUEST", False)
    monkeypatch.setattr(config, "GW_UPLINK_IF", "")
    return core_inproc


def test_handshake_state_ok_is_the_age_of_the_latest(gw):
    from awgbot.infra import gwguard
    gw.host.on(_hs("awg0"), Done(0, f"{PEER}\t{int(time.time()) - 42}\n", ""))
    state, age = gwguard.handshake_state("awg0")
    assert state == "ok" and 40 <= age <= 50, (state, age)
    assert 40 <= gwguard.handshake_age("awg0") <= 50
    assert "iface.handshake" in gw.calls


def test_handshake_state_never_absent_and_unknown(gw):
    """Четыре исхода различимы: «никогда» и «нет интерфейса» лечатся
    по-разному, а «не узнать» вовсе не повод что-то делать."""
    from awgbot.infra import gwguard
    gw.host.on(_hs("awg0"), Done(0, f"{PEER}\t0\n", ""))
    assert gwguard.handshake_state("awg0") == ("never", None)
    gw.host.on(_hs("awg9"), Done(1, "", "No such device"))
    gw.host.on(_link("awg9"), Done(1, "", "does not exist"))
    assert gwguard.handshake_state("awg9") == ("absent", None)
    gw.host.on(_hs("awg0"), Done(1, "", "Resource temporarily unavailable"))
    gw.host.on(_link("awg0"), Done(0, "5: awg0: <UP>\n", ""))
    assert gwguard.handshake_state("awg0") == ("unknown", None)
    assert gwguard.handshake_age("awg0") is None
    assert gwguard.handshake_state("bad name") == ("unknown", None), "имя не по форме — не узнать, не исключение"


def test_a_handshake_from_the_future_is_age_zero_not_negative(gw):
    from awgbot.infra import gwguard
    gw.host.on(_hs("awg0"), Done(0, f"{PEER}\t{int(time.time()) + 600}\n", ""))
    assert gwguard.handshake_state("awg0") == ("ok", 0)


def test_link_state_is_up_age_and_counters_from_the_kernel(gw):
    from awgbot.infra import gwguard
    aw = gw.awg().put("awglink", CONF)
    aw.live[PEER] = ("203.0.113.7:51821", int(time.time()) - 30, 1000, 2000)
    up, age, rx, tx = gwguard.link_state("awglink")
    assert up is True and 25 <= age <= 40 and (rx, tx) == (1000, 2000), (up, age, rx, tx)


def test_link_state_without_a_handshake_is_up_with_no_age(gw):
    from awgbot.infra import gwguard
    gw.awg().put("awglink", CONF)
    assert gwguard.link_state("awglink") == (True, None, 0, 0)


def test_link_state_of_a_lowered_or_unknown_interface_is_down(gw):
    """Интерфейс опущен (`awg show` отказал) и интерфейса без конфига —
    «не поднят», а не исключение посреди тика."""
    from awgbot.infra import gwguard
    gw.awg().put("awglink", CONF, up=False)
    assert gwguard.link_state("awglink") == (False, None, 0, 0)
    assert gwguard.link_state("awg9") == (False, None, 0, 0)


def test_link_restart_is_down_and_up_at_core(gw):
    from awgbot.infra import gwguard
    aw = gw.awg().put("awglink", CONF)
    assert gwguard.link_restart("awglink") == (True, "поднят")
    path = aw.path("awglink")
    assert [c for c in gw.host.commands() if c[0] == "awg-quick"] == [("awg-quick", "down", path),
                                                                      ("awg-quick", "up", path)]
    assert "awglink" in aw.kernel


def test_link_restart_up_brings_a_lowered_interface_back(gw):
    """Вниз не сработал (интерфейс уже опущен) — не повод не поднимать."""
    from awgbot.infra import gwguard
    aw = gw.awg().put("awglink", CONF, up=False)
    assert gwguard.link_restart("awglink") == (True, "поднят")
    assert "awglink" in aw.kernel


def test_link_restart_refused_says_why_without_raising(gw):
    from awgbot.infra import gwguard
    gw.awg().put("awglink", CONF)
    gw.host.on(("awg-quick", "up"), Done(1, "", "RTNETLINK answers: Address already in use"))
    ok, why = gwguard.link_restart("awglink")
    assert ok is False and why.startswith("не поднялся: failed") and "Address already in use" in why, why
    ok, why = gwguard.link_restart("awg9")
    assert ok is False and "invalid" in why, why


def test_uplink_is_the_interface_with_the_same_server_host_as_the_link(gw, monkeypatch):
    """Автодетект: не-линк интерфейс с тем же хостом Endpoint, что у линка
    (тот же ВПС); резервный линк `awgrsv` аплинком не бывает."""
    from awgbot.infra import gwguard
    monkeypatch.setattr(gwguard, "script_status", lambda: {})
    aw = gw.awg()
    other = wgkey("DUMMYOTHER")
    for name, pub, where in (("awglink", PEER, "203.0.113.7:51821"), ("awg0", PEER2, "203.0.113.7:43125"),
                             ("awg1", other, "198.51.100.9:43125"), ("awgrsv", wgkey("DUMMYRSV"), "203.0.113.7:9")):
        aw.put(name, f"[Interface]\nPrivateKey = {PRIV}\n\n[Peer]\nPublicKey = {pub}\nAllowedIPs = 10.0.0.0/8\n")
        aw.live[pub] = (where, 0, 0, 0)
    gw.host.on(NAMES, Done(0, "awglink awg1 awg0 awgrsv\n", ""))
    assert gwguard.uplink_interface() == "awg0"
    aw.live[PEER2] = ("[2001:db8::7]:43125", 0, 0, 0)
    aw.live[PEER] = ("[2001:db8::7]:51821", 0, 0, 0)
    assert gwguard.uplink_interface() == "awg0", "адрес IPv6 в скобках — тот же хост"


def test_uplink_falls_back_to_the_only_other_interface(gw, monkeypatch):
    from awgbot.infra import gwguard
    monkeypatch.setattr(gwguard, "script_status", lambda: {})
    gw.host.on(NAMES, Done(0, "awglink awgrsv awg3\n", ""))
    assert gwguard.uplink_interface() == "awg3"
    gw.host.on(NAMES, Done(0, "awglink awg3 awg4\n", ""))
    assert gwguard.uplink_interface() == "", "два кандидата без общего хоста — не гадать"
    gw.host.on(NAMES, ApiError("unavailable", {"cmd": "awg"}))
    assert gwguard.uplink_interface() == "", "имён не узнать — пусто, не исключение"


def test_uplink_from_conf_or_script_status_asks_core_nothing(gw, monkeypatch):
    from awgbot.infra import gwguard
    monkeypatch.setattr(config, "GW_UPLINK_IF", "awg7")
    assert gwguard.uplink_interface() == "awg7"
    monkeypatch.setattr(config, "GW_UPLINK_IF", "")
    monkeypatch.setattr(gwguard, "script_status", lambda: {"UPLINK_IF": "awg0"})
    assert gwguard.uplink_interface() == "awg0"
    assert gw.calls == [], gw.calls


def test_peer_pubkey_endpoint_host_and_uplink_pubkey(gw, monkeypatch):
    from awgbot.infra import gwguard
    aw = gw.awg().put("awg0", CONF)
    aw.live[PEER] = ("203.0.113.7:43125", 0, 0, 0)
    assert gwguard.peer_pubkey("awg0") == PEER
    assert gwguard._endpoint_host("awg0") == "203.0.113.7"
    assert gwguard.peer_pubkey("awg9") == "" and gwguard._endpoint_host("awg9") == ""
    monkeypatch.setattr(config, "GW_UPLINK_IF", "awg0")
    assert gwguard.uplink_pubkey() == ("awg0", wgkeys.pubkey_of(PRIV)), "ключ аплинка — открытый, выведен core"


def test_set_peer_endpoint_reports_instead_of_raising(gw):
    from awgbot.infra import gwguard
    gw.awg().put("awg0", CONF)
    assert gwguard.set_peer_endpoint("awg0", PEER, "203.0.113.9:43125") is True
    assert ("awg", "set", "awg0", "peer", PEER, "endpoint", "203.0.113.9:43125") in gw.host.commands()
    assert gwguard.set_peer_endpoint("awg0", PEER, "203.0.113.9") is False
    assert gwguard.set_peer_endpoint("awg9", PEER, "203.0.113.9:43125") is False
    gw.host.on(("awg", "set"), Done(1, "", "No such device"))
    assert gwguard.set_peer_endpoint("awg0", PEER, "203.0.113.9:43125") is False


def test_interfaces_reads_the_kernel_names(gw):
    from awgbot.infra import gwguard
    gw.host.on(NAMES, Done(0, "awg0 awglink\n", ""))
    assert gwguard.interfaces() == ["awg0", "awglink"]
    gw.host.on(NAMES, Done(1, "", "boom"))
    assert gwguard.interfaces() == []


def test_the_guest_instance_never_reaches_core(gw, monkeypatch):
    """Гостевой экземпляр (бот второй стороны в зоне резерва) — не шлюз:
    интерфейсов хоста он не читает и не трогает, к core не ходит ни разу."""
    from awgbot.infra import coreclient, gwguard
    asked = []
    monkeypatch.setattr(config, "GUEST", True)
    for name in ("iface", "route", "dns", "unit"):
        monkeypatch.setattr(coreclient, name, lambda n=name: asked.append(n) or (_ for _ in ()).throw(AssertionError))
    assert gwguard.interfaces() == []
    assert gwguard._endpoint_host("awg0") == "" and gwguard.peer_pubkey("awg0") == ""
    assert gwguard.set_peer_endpoint("awg0", PEER, "203.0.113.9:1") is False
    assert gwguard.uplink_interface() == "" and gwguard.uplink_pubkey() == ("", "")
    assert gwguard.handshake_state("awg0") == ("unknown", None) and gwguard.handshake_age("awg0") is None
    assert gwguard.link_state("awglink") == (False, None, 0, 0)
    ok, why = gwguard.link_restart("awglink")
    assert ok is False and "гостевой" in why
    assert gwguard.default_route() == {"present": False, "dev": "", "via": ""}
    assert gwguard.uplink_policy("awg0") == {"rule": False, "route": False}
    assert gwguard.uplink_policy_ensure("awg0") == []
    assert gwguard.upstream_stats() is None and gwguard.dns_local("x.local") is None
    assert gwguard.iface_for_subnet("192.168.1.0/24") is None
    assert gwguard.avahi_browse_available() is False and gwguard.avahi_browse() is None
    assert gwguard.avahi_active() is None and gwguard.dnsmasq_active() is None
    assert asked == [] and gw.calls == [] and gw.host.events == [], ("гость дошёл до core", asked, gw.calls)


def test_handshake_with_both_its_programs_fits_in_its_time_class(env):
    """Интерфейса нет — две программы по сроку чтения (рукопожатие и `ip link`):
    в класс «чтение» (5 с) они не укладываются, класс операции — «применение».
    Иначе медленный хост давал бы отказ по сроку вызова вместо «интерфейса нет»."""
    from awgbot.common import timeouts
    from awgbot.proto.ops import time_ms
    env.host.on(_hs("awg9"), Done(1, "", "Unable to access interface: No such device"))
    env.host.on(_link("awg9"), Done(1, "", 'Device "awg9" does not exist.'))
    env.stub.handshake("awg9")
    spent = sum(e.timeout for e in env.host.events if e.kind == "run")
    ceiling = time_ms(ops_of(iface_api.Api, "iface")["handshake"])
    assert ceiling == timeouts.CLASS_MS["apply"], ceiling
    assert spent > timeouts.CLASS_MS["read"] / 1000, "две программы укладываются в чтение — проверка ни о чём"
    assert spent < ceiling / 1000, f"сроки программ {spent} с — не меньше потолка операции"
