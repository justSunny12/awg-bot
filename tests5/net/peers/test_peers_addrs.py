"""Адреса интерфейсов сервера: адреса конфига со вторым адресом, постановка и снятие второго адреса, адреса со
слов ядра.

Цена ошибки: второй адрес не дошёл до службы хоста, а вызывающий считает его поставленным; отказ службы хоста
при постановке адреса проглочен — адреса нет, и следа тоже; отказ чтения адресов стал «адресов нет».
"""
from __future__ import annotations

import pytest

from tests5.kit import refused

from . import _make
from ._make import MAIN, PROBE_ADDR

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

