"""Итог прогона обвязки о локальной сети в шаге такта `observe`: интерфейс VPN-транзита и причина неприменённого
раздела — из обхода `gw.host` того же такта (`probe.plumbing`), своего чтения итога у модуля нет.

Цена ошибки: модуль читает итог прогона сам — второе чтение того же факта за такт и расхождение с обходом (экран
говорит одно, обход — другое); «не узнать» принято за «интерфейс переехал» — перевыставление обвязки по догадке;
причина неприменённого раздела потеряна — человек видит «таблицы нет» вместо настоящей причины.
"""
from __future__ import annotations

from ._make import LAN_IF, check, lan_stand, probe


def _reasserts(scene) -> list[str]:
    return [str(c.args["why"]) for c in scene.gw_host.calls if c.op == "reassert"]


def test_the_interface_of_the_transit_comes_from_the_probe_of_the_tick(tmp_path):
    st, scene, _ = lan_stand(tmp_path)
    transit, checks = st.api.observe(probe(lan_if="br0"))
    assert transit is not None and transit.iface == "br0", transit
    assert "link.gw_state" not in scene.ops(), "итог прогона обвязки прочитан мимо обхода gw.host"


def test_a_failed_section_is_named_by_its_code(tmp_path):
    st, scene, _ = lan_stand(tmp_path)
    scene.lan_table = False
    _, checks = st.api.observe(probe(lan_fail="lan_port53"))
    failed = [c for c in checks if c.code == "transit" and c.ok is False]
    assert failed and failed[0].note is not None and failed[0].note.names == ("lan_port53",), checks
    table = check(checks, "lan_table")
    assert table.ok is False and table.note is not None and table.note.names == ("lan_port53",), table
    assert _reasserts(scene) == [], "раздел не применился по известной причине — а обвязку перевыставили"


def test_a_moved_interface_is_healed_and_told(tmp_path):
    st, scene, _ = lan_stand(tmp_path)
    scene.addr_on = "br0"                                # OMV собрал мост: адрес шлюза теперь на нём
    _, checks = st.api.observe(probe(lan_if=LAN_IF))
    moved = [c for c in checks if c.code == "transit" and c.note is not None and c.note.code == "moved"]
    assert moved and moved[0].note is not None and moved[0].note.names == (LAN_IF, "br0") and moved[0].heal, checks
    assert _reasserts(scene) == ["repair"]


def test_an_unread_result_is_not_a_move_nor_a_failure(tmp_path):
    """Итог прогона не прочитан (`lan_if`, `lan_fail` — `None`): переезд не сверяется, причины нет."""
    st, scene, _ = lan_stand(tmp_path)
    scene.addr_on = "br0"
    transit, checks = st.api.observe(probe(lan_if=None, lan_fail=None))
    assert transit is not None and transit.iface is None, transit
    assert not [c for c in checks if c.code == "transit"], checks
    assert _reasserts(scene) == [], "по «не узнать» обвязку перевыставили"


def test_a_table_removed_by_someone_else_is_still_healed_when_the_result_is_unread(tmp_path):
    """Снесённую таблицу решает её собственное чтение, а не итог прогона: «не узнать» итога лечение не отменяет."""
    st, scene, _ = lan_stand(tmp_path)
    scene.lan_table = False
    _, checks = st.api.observe(probe(lan_if=None, lan_fail=None))
    table = check(checks, "lan_table")
    assert table.ok is False and table.heal, table
    assert _reasserts(scene) == ["repair"]
