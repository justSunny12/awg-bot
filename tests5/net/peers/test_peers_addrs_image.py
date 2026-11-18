"""Адреса интерфейсов сервера (второй адрес — ответчик кворума) и образы интерфейсов для пакета резерва.

Цена ошибки: второй адрес не дошёл до службы хоста, а кворум считает ответчик поставленным; отказ службы
хоста при постановке адреса проглочен — ответчик кворума молчит, и голос пропадает без следа; отказ чтения
адресов стал «адресов нет»; пакет резерва уходит с образом без части интерфейсов или пиров и выглядит
полным — второй сервер поднимает клон без устройств.
"""
from __future__ import annotations

import pytest

from awgbot.agent.kernel.host import HostRefusal, HostRefused
from awgbot.core.iface.model import Defined, IfaceImage, IfacePeer, Opt
from awgbot.core.job.model import Job, Started
from awgbot.core.model import Ran
from tests5.kit import refused

from . import _make
from ._make import MAIN, MOVING, PROBE_ADDR

JOB = "0123456789abcdef"
OTHER_PROBE = "169.254.88.65/26"


def _general(e, op: str, code: str, why: str) -> None:
    """Отказ службы хоста отдан клиенту общей формой `unavailable{via: core, op, code, why}`."""
    got = (e.name, e.data.get("via"), e.data.get("op"), e.data.get("code"), e.data.get("why"))
    assert got == ("unavailable", "core", op, code, why), f"отказ службы хоста отдан не общей формой: {got}"


# ── адреса ───────────────────────────────────────────────────────────────────

def test_addrs_are_the_config_addresses_with_the_second_one(tmp_path):
    st, ports = _make.peers_stand(tmp_path)
    assert list(st.api.addrs(MAIN)) == ["10.8.1.1/24", PROBE_ADDR], "второй адрес интерфейса не в перечне"


def test_unreadable_addrs_are_a_refusal_not_an_empty_list(tmp_path):
    st, ports = _make.peers_stand(tmp_path, _make.main_box(unreadable=True))
    e = refused(st.api.addrs, MAIN)
    assert e.name == "unavailable" and e.data.get("why") == "read", f"непрочитанный конфиг стал «адресов нет»: {e}"


@pytest.mark.parametrize("changed", [True, False])
def test_addr_put_sends_the_address_to_the_host_and_says_whether_the_config_changed(tmp_path, changed):
    st, ports = _make.peers_stand(tmp_path)
    host = ports.scene.host
    host.answer("iface.addr_put", changed)
    assert st.api.addr_put(MAIN, OTHER_PROBE) is changed, "ответ службы хоста о правке конфига потерян"
    assert host.calls_of("iface.addr_put") == [{"iface": MAIN, "cidr": OTHER_PROBE}], \
        "второй адрес не дошёл до службы хоста как есть"


def test_addr_put_refused_by_the_host_is_the_general_refusal(tmp_path):
    st, ports = _make.peers_stand(tmp_path)
    ports.scene.host.refuse("iface.addr_put", "failed", why="exit", detail="DUMMY")
    _general(refused(st.api.addr_put, MAIN, OTHER_PROBE), "iface.addr_put", "failed", "exit")


@pytest.mark.parametrize("changed", [True, False])
def test_addr_drop_takes_the_address_off_through_the_host(tmp_path, changed):
    st, ports = _make.peers_stand(tmp_path)
    host = ports.scene.host
    host.answer("iface.addr_del", changed)
    assert st.api.addr_drop(MAIN, PROBE_ADDR) is changed
    assert host.calls_of("iface.addr_del") == [{"iface": MAIN, "cidr": PROBE_ADDR}], \
        "второй адрес не снят через службу хоста"


def test_addr_drop_refused_by_the_host_is_the_general_refusal(tmp_path):
    st, ports = _make.peers_stand(tmp_path)
    ports.scene.host.refuse("iface.addr_del", "failed", why="exit", detail="DUMMY")
    _general(refused(st.api.addr_drop, MAIN, PROBE_ADDR), "iface.addr_del", "failed", "exit")


def test_live_addrs_are_what_the_kernel_says(tmp_path):
    st, ports = _make.peers_stand(tmp_path)
    assert list(st.api.live_addrs(MAIN)) == ["10.8.1.1/24", PROBE_ADDR]


def test_live_addrs_of_a_missing_interface_are_empty(tmp_path):
    """Интерфейса в ядре нет — адресов нет (это факт ядра, а не отказ)."""
    st, ports = _make.peers_stand(tmp_path, _make.main_box(up=False))
    assert list(st.api.live_addrs(MAIN)) == []


def test_live_addrs_refused_by_the_host_are_a_refusal_not_empty(tmp_path):
    st, ports = _make.peers_stand(tmp_path)
    ports.scene.refuse("iface.live_addrs", "unavailable", "absent")
    _general(refused(st.api.live_addrs, MAIN), "iface.live_addrs", "unavailable", "absent")


# ── образы для пакета резерва ────────────────────────────────────────────────

def _image(name: str, addr: str, port: int, n: int) -> IfaceImage:
    return IfaceImage(name=name, addr=addr, port=port, priv=_make.key(0x02 + n), mtu=None,  # type: ignore[arg-type]
                      opts=(Opt("Jc", "4"),),
                      peers=(IfacePeer(pub=_make.key(0x50 + n), psk=_make.key(0x70 + n),        # type: ignore[arg-type]
                                       ip=addr.split("/")[0].rsplit(".", 1)[0] + ".6"),))        # type: ignore[arg-type]


def _flat(image) -> tuple:
    """Образ значениями полей (у агента — свои типы модели того же состава)."""
    return (image.name, image.addr, image.port, image.priv, image.mtu,
            tuple((o.key, o.value) for o in image.opts), tuple((p.pub, p.psk, p.ip) for p in image.peers))


IMAGES = {MAIN: _image(MAIN, "10.8.1.1/24", 51820, 0), MOVING: _image(MOVING, "10.8.2.1/24", 51821, 1)}


def _with_window(tmp_path):
    """Сервер с интерфейсом окна переезда, заведённым операцией договора."""
    st, ports = _make.peers_stand(tmp_path, _make.main_box(), _make.moving_box())
    host = ports.scene.host
    host.answer("iface.define", Started(job=JOB))
    host.answer("job.wait", Job(id=JOB, kind="ifdefine", ran=Ran(end="ok", how="created")))
    host.answer("iface.define_result", Defined(created=True, port=51821))
    st.api.iface_define(MOVING, "10.8.2", 51821)
    return st, ports


def _images(host, refuse: dict[str, HostRefusal] | None = None) -> None:
    def image(iface: str) -> IfaceImage:
        if refuse and iface in refuse:
            raise HostRefused(refuse[iface])
        return IMAGES[iface]
    host.answer_with("iface.image", image)


def test_package_image_is_every_server_interface_main_first(tmp_path):
    st, ports = _with_window(tmp_path)
    _images(ports.scene.host)
    got = st.api.package_image()
    assert [i.name for i in got] == [MAIN, MOVING], "образы не всех интерфейсов или основной не первым"
    assert [_flat(i) for i in got] == [_flat(IMAGES[MAIN]), _flat(IMAGES[MOVING])], \
        "образ интерфейса изменён по дороге в пакет"


@pytest.mark.parametrize("code,why", [("limit", "peers"), ("failed", "read")])
@pytest.mark.parametrize("which", [MAIN, MOVING])
def test_one_interface_image_refused_refuses_the_whole_read(tmp_path, which, code, why):
    """Пиров больше предела или модель не принята — у одного интерфейса: отказ всего чтения, а не образ без
    него. Пакет без части интерфейсов (или пиров) выглядел бы полным, и второй сервер поднял бы клон без
    устройств."""
    st, ports = _with_window(tmp_path)
    _images(ports.scene.host, {which: HostRefusal(op="iface.image", code=code, why=why,  # type: ignore[arg-type]
                                                  detail="DUMMY", path="")})
    _general(refused(st.api.package_image), "iface.image", code, why)
