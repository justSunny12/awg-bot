"""Адреса интерфейсов сервера со слов ядра.

Цена ошибки: отказ чтения адресов стал «адресов нет»; интерфейса в ядре нет, а чтение отказывает вместо пустого
перечня.
"""
from __future__ import annotations

import pytest

from tests5.kit import refused

from . import _make
from ._make import MAIN, PROBE_ADDR


def _general(e, op: str, code: str, why: str) -> None:
    """Отказ службы хоста отдан клиенту общей формой `unavailable{via: core, op, code, why}`."""
    got = (e.name, e.data.get("via"), e.data.get("op"), e.data.get("code"), e.data.get("why"))
    assert got == ("unavailable", "core", op, code, why), f"отказ службы хоста отдан не общей формой: {got}"


# ── адреса со слов ядра ──────────────────────────────────────────────────────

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

