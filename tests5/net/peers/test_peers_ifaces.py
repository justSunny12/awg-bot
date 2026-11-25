"""Интерфейсы сервера и пиры в них: второй интерфейс переезда (`iface_define`, `iface_promote`, `iface_retire`),
постановка и снятие пиров, занятые адреса, факты конфигов и ядра, параметры для конфигов устройств.

Цена ошибки: переезд заводит второй интерфейс поверх основного или гасит основной; финал переезда пишет порт,
который не прочитан, и после перезапуска сервер слушает не тот порт; пир ставится с адресом чужой подсети;
занятость адресов считается по сети, а не по записанному адресу, и новое устройство получает адрес соседа;
отказ чтения конфигов становится «конфигов нет» и таблица файервола собирается без портов.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from awgbot.agent.peers import model as peers_model
from awgbot.agent.peers.model import Iface
from awgbot.core.iface.model import Defined, Peer
from awgbot.core.job.model import Job, Started
from awgbot.core.model import Ran
from awgbot.proto.errors import ApiError
from tests5.kit import refused

from . import _make
from ._make import MAIN, MOVING, Dev

JOB = "0123456789abcdef"


def _why(e) -> tuple[str, object]:
    return e.value.name, e.value.data.get("why")


def _define_answers(host, *, how="created", created=True, port=51821):
    host.answer("iface.define", Started(job=JOB))
    host.answer("job.wait", Job(id=JOB, kind="ifdefine", ran=Ran(end="ok", how=how)))
    host.answer("iface.define_result", Defined(created=created, port=port))


def _two(tmp_path, **kw):
    st, ports = _make.peers_stand(tmp_path, _make.main_box(), _make.moving_box(), **kw)
    return st, ports


# ── второй интерфейс переезда ────────────────────────────────────────────────

def test_define_makes_the_moving_interface_and_ifaces_lists_it_second(tmp_path):
    st, ports = _two(tmp_path)
    _define_answers(ports.scene.host)
    got = st.api.iface_define(MOVING, "10.8.2", 51821)
    assert got.created is True and got.iface.name == MOVING and got.iface.role == "moving"
    assert got.iface.subnet == "10.8.2.0/24" and got.iface.port == 51821
    assert ports.scene.host.calls_of("iface.define") == [{"iface": MOVING, "subnet_prefix": "10.8.2",
                                                          "listen_port": 51821}]
    assert [(i.name, i.role) for i in st.api.ifaces()] == [(MAIN, "main"), (MOVING, "moving")], \
        "основной не первым или окно не записано"


def test_define_of_an_existing_conf_is_no_error(tmp_path):
    st, ports = _two(tmp_path)
    _define_answers(ports.scene.host, how="exists", created=False)
    got = st.api.iface_define(MOVING, "10.8.2", None)
    assert got.created is False, "уже бывший конфиг назван созданным"
    assert [i.name for i in st.api.ifaces()] == [MAIN, MOVING]


def test_define_refuses_the_main_name_before_the_host(tmp_path):
    st, ports = _two(tmp_path)
    with pytest.raises(ApiError) as e:
        st.api.iface_define(MAIN, "10.8.2", None)
    assert _why(e) == ("failed", peers_model.MAIN)
    assert ports.scene.host.calls_of("iface.define") == [], "заведение основного дошло до службы хоста"


def test_a_refused_define_job_is_failed_script_with_its_words(tmp_path):
    st, ports = _two(tmp_path)
    host = ports.scene.host
    host.answer("iface.define", Started(job=JOB))
    host.answer("job.wait", Job(id=JOB, kind="ifdefine", ran=Ran(end="refused", why="module", text="DUMMY")))
    with pytest.raises(ApiError) as e:
        st.api.iface_define(MOVING, "10.8.2", None)
    assert _why(e) == ("failed", peers_model.SCRIPT)
    assert (e.value.data.get("end"), e.value.data.get("ran_why")) == ("refused", "module")
    assert [i.name for i in st.api.ifaces()] == [MAIN], "несозданный интерфейс записан окном"


def test_a_busy_define_is_the_host_refusal_as_it_is(tmp_path):
    st, ports = _two(tmp_path)
    ports.scene.host.refuse("iface.define", "busy", why="job")
    e = refused(st.api.iface_define, MOVING, "10.8.2", None)
    assert e.name == "unavailable"
    assert (e.data.get("via"), e.data.get("code"), e.data.get("why")) == ("core", "busy", "job")


def test_promote_writes_its_own_settings_with_the_port_from_the_conf(tmp_path):
    st, ports = _two(tmp_path)
    _define_answers(ports.scene.host)
    st.api.iface_define(MOVING, "10.8.2", 51821)
    st.api.iface_promote(MOVING)
    got = (st.conf.get(peers_model.AWG_INTERFACE), st.conf.get(peers_model.SUBNET_PREFIX),
           st.conf.get(peers_model.SUBNET_CIDR), st.conf.get(peers_model.SERVER_PORT))
    assert got == (MOVING, "10.8.2", "10.8.2.0/24", 51821), "финал переезда записал не те ключи основного"


def test_promote_of_a_non_window_interface_is_no_iface_and_writes_nothing(tmp_path):
    st, ports = _two(tmp_path)
    with pytest.raises(ApiError) as e:
        st.api.iface_promote(MOVING)
    assert _why(e) == ("failed", peers_model.NO_IFACE)
    assert st.conf.get(peers_model.AWG_INTERFACE) == "awg0"


def test_promote_with_the_port_unread_writes_nothing(tmp_path):
    st, ports = _two(tmp_path)
    _define_answers(ports.scene.host)
    st.api.iface_define(MOVING, "10.8.2", 51821)
    ports.scene.refuse("iface.params", "failed", "read")
    ports.scene.refuse("iface.heads", "failed", "read")
    e = refused(st.api.iface_promote, MOVING)
    assert e.name == "unavailable" and e.data.get("via") == "core"
    assert (st.conf.get(peers_model.AWG_INTERFACE), st.conf.get(peers_model.SERVER_PORT)) == ("awg0", 0), \
        "финал переезда записал ключи без прочитанного порта"


def test_retire_puts_the_window_down_and_drops_its_row(tmp_path):
    st, ports = _two(tmp_path)
    _define_answers(ports.scene.host)
    st.api.iface_define(MOVING, "10.8.2", 51821)
    ports.scene.host.answer("iface.retire", True)
    assert st.api.iface_retire(MOVING) is True
    assert ports.scene.host.calls_of("iface.retire") == [{"iface": MOVING}]
    assert [i.name for i in st.api.ifaces()] == [MAIN], "погашенное окно осталось в перечне"


def test_retire_says_false_when_the_window_was_not_in_the_kernel(tmp_path):
    st, ports = _two(tmp_path)
    _define_answers(ports.scene.host)
    st.api.iface_define(MOVING, "10.8.2", 51821)
    ports.scene.host.answer("iface.retire", False)
    assert st.api.iface_retire(MOVING) is False


def test_retire_refuses_the_main_interface(tmp_path):
    st, ports = _two(tmp_path)
    ports.scene.host.answer("iface.retire", True)
    with pytest.raises(ApiError) as e:
        st.api.iface_retire(MAIN)
    assert _why(e) == ("failed", peers_model.MAIN)
    assert ports.scene.host.calls_of("iface.retire") == [], "основной погашен"


# ── пиры устройств ───────────────────────────────────────────────────────────

def test_put_sends_one_peer_with_its_32_and_answers_whether_it_was_new(tmp_path):
    st, ports = _make.peers_stand(tmp_path)
    d = Dev(5, "10.8.1.6")
    assert st.api.put(MAIN, d.pub, d.psk, "10.8.1.6") is True
    assert ports.scene.calls("iface.peer_put") == [{"iface": MAIN, "peer": Peer(pub=d.pub, psk=d.psk,
                                                                                  ips=("10.8.1.6/32",))}]
    assert st.api.put(MAIN, d.pub, d.psk, "10.8.1.6") is False, "повтор назван новым пиром"


def test_put_outside_the_subnet_is_failed_address(tmp_path):
    st, ports = _make.peers_stand(tmp_path)
    d = Dev(5, "10.9.9.6")
    with pytest.raises(ApiError) as e:
        st.api.put(MAIN, d.pub, d.psk, "10.9.9.6")
    assert _why(e) == ("failed", peers_model.ADDRESS)
    assert ports.scene.calls("iface.peer_put") == [], "пир чужой подсети ушёл к службе хоста"


# ── пиры-зонды кворума ───────────────────────────────────────────────────────

PROBE_IP = "169.254.88.5"                # адрес блока зондов в сети второго адреса основного интерфейса


def test_probe_put_sends_one_peer_with_its_32_and_answers_whether_it_was_new(tmp_path):
    st, ports = _make.peers_stand(tmp_path)
    d = Dev(5, PROBE_IP)
    assert st.api.probe_put(MAIN, d.pub, d.psk, PROBE_IP) is True
    assert ports.scene.calls("iface.peer_put") == [{"iface": MAIN, "peer": Peer(pub=d.pub, psk=d.psk,
                                                                                  ips=(f"{PROBE_IP}/32",))}]
    assert st.api.probe_put(MAIN, d.pub, d.psk, PROBE_IP) is False, "повтор назван новым пиром"


def test_probe_put_outside_the_probe_block_is_failed_address(tmp_path):
    st, ports = _make.peers_stand(tmp_path)
    d = Dev(5, "10.8.1.6")
    with pytest.raises(ApiError) as e:
        st.api.probe_put(MAIN, d.pub, d.psk, "10.8.1.6")
    assert _why(e) == ("failed", peers_model.ADDRESS)
    assert ports.scene.calls("iface.peer_put") == [], "пир-зонд с адресом подсети пользователей ушёл к службе хоста"


def test_probe_put_refused_by_the_host_is_the_common_refusal(tmp_path):
    st, ports = _make.peers_stand(tmp_path)
    d = Dev(5, PROBE_IP)
    ports.scene.refuse("iface.peer_put", "invalid", "address")
    e = refused(st.api.probe_put, MAIN, d.pub, d.psk, PROBE_IP)
    assert e.name == "unavailable"
    assert (e.data.get("via"), e.data.get("code"), e.data.get("why")) == ("core", "invalid", "address")


def test_put_with_a_probe_block_address_is_still_failed_address(tmp_path):
    st, ports = _make.peers_stand(tmp_path)
    d = Dev(5, PROBE_IP)
    with pytest.raises(ApiError) as e:
        st.api.put(MAIN, d.pub, d.psk, PROBE_IP)
    assert _why(e) == ("failed", peers_model.ADDRESS)
    assert ports.scene.calls("iface.peer_put") == [], "зонд положен операцией пиров устройств"


@pytest.mark.parametrize("op", ["put", "probe_put", "params", "occupied", "addr_put"])
def test_an_interface_that_is_not_the_servers_is_no_iface(tmp_path, op):
    st, ports = _make.peers_stand(tmp_path)
    d = Dev(5, "10.8.1.6")
    args = {"put": ("awglink1", d.pub, d.psk, "10.8.1.6"), "params": ("awglink1",), "occupied": ("awglink1",),
            "probe_put": ("awglink1", d.pub, d.psk, PROBE_IP),
            "addr_put": ("awglink1", "169.254.88.2/26")}[op]
    with pytest.raises(ApiError) as e:
        getattr(st.api, op)(*args)
    assert _why(e) == ("failed", peers_model.NO_IFACE), "линк слота принят за интерфейс сервера"


def test_probe_put_to_an_interface_that_is_not_the_servers_is_no_iface_before_the_address_is_looked_at(
        tmp_path: Path) -> None:
    st, ports = _make.peers_stand(tmp_path)
    d = Dev(5, "10.8.1.6")
    with pytest.raises(ApiError) as e:
        st.api.probe_put("awglink1", d.pub, d.psk, "10.8.1.6")
    assert _why(e) == ("failed", peers_model.NO_IFACE), "чужой интерфейс назван негодным адресом"
    assert ports.scene.calls("iface.peer_put") == []


def test_drop_takes_the_peer_out_and_says_whether_it_was_there(tmp_path):
    d = Dev(5, "10.8.1.6")
    st, ports = _make.peers_stand(tmp_path, _make.placed(_make.main_box(), d), devices=[d])
    assert st.api.drop(MAIN, d.pub) is True
    assert st.api.drop(MAIN, d.pub) is False, "снятый пир снят второй раз"
    assert [c["pub"] for c in ports.scene.calls("iface.peer_del")] == [d.pub, d.pub]


def test_occupied_addresses_are_the_first_address_of_each_line_as_written(tmp_path):
    box = _make.main_box()
    box.file[_make.key(0x60)] = ("10.8.1.7/32", "10.20.0.0/24")
    box.file[_make.key(0x61)] = ("10.8.1.9/24",)                 # записан не /32 — берётся как записан
    st, _ = _make.peers_stand(tmp_path, box)
    assert sorted(st.api.occupied(MAIN)) == ["10.8.1.7", "10.8.1.9"], "занятые адреса приведены к сети или неполны"


# ── параметры, факты конфигов и ядра ─────────────────────────────────────────

def test_params_carry_the_server_key_psk_port_and_options(tmp_path):
    st, _ = _make.peers_stand(tmp_path)
    got = st.api.params(MAIN)
    assert (got.iface, got.pub, got.psk, got.port) == (MAIN, _make.SERVER_PUB, _make.SERVER_PSK, 51820)
    assert [(o.key, o.value) for o in got.opts] == [("Jc", "4"), ("H1", "1")]


def test_params_are_remembered_for_ten_minutes(tmp_path):
    st, ports = _make.peers_stand(tmp_path)
    st.api.params(MAIN)
    st.clock.shift(minutes=9)
    st.api.params(MAIN)
    assert len(ports.scene.calls("iface.params")) == 1, "параметры перечитаны раньше срока памяти"
    st.clock.shift(minutes=2)
    st.api.params(MAIN)
    assert len(ports.scene.calls("iface.params")) == 2, "память параметров не истекает"


def test_ifaces_names_the_declared_port_beside_the_conf_one(tmp_path):
    st, _ = _make.peers_stand(tmp_path, settings={"app.network.server_port": 443})
    main = st.api.ifaces()[0]
    assert main == Iface(name=MAIN, role="main", subnet="10.8.1.0/24", port=51820, declared=443), \
        "основной интерфейс назван не так (подсеть вне блока зондов, порт конфига, порт настройки)"


def test_heads_refused_is_a_refusal_not_a_short_list(tmp_path):
    st, ports = _make.peers_stand(tmp_path)
    ports.scene.refuse("iface.heads", "failed", "read")
    e = refused(st.api.heads)
    assert e.name == "unavailable" and (e.data.get("code"), e.data.get("why")) == ("failed", "read")


def test_show_of_an_interface_not_in_the_kernel_is_a_refusal_not_no_peers(tmp_path):
    st, _ = _make.peers_stand(tmp_path, _make.main_box(up=False))
    refused(st.api.show, MAIN)


def test_link_allowed_put_without_a_peer_is_failed_no_peer(tmp_path):
    box = _make.Box(name="awgpair0", addrs=("10.99.0.1/30",))
    st, ports = _make.peers_stand(tmp_path, _make.main_box(), box)
    ports.scene.host.answer("iface.peer_allowed_live", None)
    with pytest.raises(ApiError) as e:
        st.api.link_allowed_put("awgpair0", ["0.0.0.0/0"])
    assert _why(e) == ("failed", peers_model.NO_PEER)
    assert ports.scene.host.calls_of("iface.peer_allowed_live") == []


def test_link_allowed_put_sets_the_nets_on_the_standing_peer_in_the_kernel(tmp_path):
    box = _make.Box(name="awgpair0", addrs=("10.99.0.1/30",))
    pair = _make.key(0x70)
    box.file[pair] = ("10.99.0.2/32",)
    box.kernel.add(pair)
    st, ports = _make.peers_stand(tmp_path, _make.main_box(), box)
    ports.scene.host.answer("iface.peer_allowed_live", None)
    st.api.link_allowed_put("awgpair0", ["0.0.0.0/0"])
    assert ports.scene.host.calls_of("iface.peer_allowed_live") == [
        {"iface": "awgpair0", "pub": pair, "allowed": ("0.0.0.0/0",)}], "разрешённые адреса не стоящему пиру линка"


def test_link_live_without_a_peer_is_empty_and_zeros(tmp_path):
    box = _make.Box(name="awgpair0", addrs=("10.99.0.1/30",))
    st, _ = _make.peers_stand(tmp_path, _make.main_box(), box)
    got = st.api.link_live("awgpair0")
    assert (got.handshake, got.rx, got.tx, got.endpoint) == (None, 0, 0, None)
