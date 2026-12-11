"""Замечание `conf_unreadable` по ответу службы хоста: файла нет — свой признак, не читается — код причины и путь,
который служба хоста назвала; её молчание — не замечание.

Цена ошибки: администратор читает код провода вместо «файла нет» или ищет файл по пути, которого на хосте с другим
каталогом конфигов нет.
"""
from __future__ import annotations

from awgbot.agent.peers import remarks

from . import _make
from ._make import MAIN


def _conf(st) -> list[dict[str, object]]:
    return [dict(r.data) for r in st.remarks() if r.code == "conf_unreadable"]


def test_a_missing_conf_is_absent_without_a_path(tmp_path):
    st, ports = _make.peers_stand(tmp_path)
    ports.scene.refuse("iface.conf_peers", "invalid", "unknown")     # так служба хоста отвечает, когда файла нет
    assert _conf(st) == [{"iface": MAIN, "why": "absent"}]


def test_an_unreadable_conf_carries_the_reason_and_the_named_path(tmp_path):
    st, _ = _make.peers_stand(tmp_path, _make.main_box(unreadable=True))
    assert _conf(st) == [{"iface": MAIN, "why": "read", "path": f"/etc/amnezia/amneziawg/{MAIN}.conf",
                          "detail": "EACCES"}]


def test_a_long_detail_is_capped(tmp_path):
    st, ports = _make.peers_stand(tmp_path)
    ports.scene.fail["iface.conf_peers"] = _make.refused("iface.conf_peers", "failed", "exit", detail="x" * 500).refusal
    assert _conf(st)[0]["detail"] == "x" * remarks.DETAIL_MAX


def test_another_refusal_keeps_its_code(tmp_path):
    st, ports = _make.peers_stand(tmp_path)
    ports.scene.refuse("iface.conf_peers", "invalid", "form")
    assert _conf(st) == [{"iface": MAIN, "why": "form", "detail": "DUMMY"}]


def test_a_silent_host_is_not_a_remark(tmp_path):
    st, ports = _make.peers_stand(tmp_path)
    ports.scene.refuse("iface.conf_peers", "unavailable", "connect")
    assert _conf(st) == []
