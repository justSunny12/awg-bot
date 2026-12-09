"""Шаг такта VPN-транзита берёт строки юнита из обхода `gw.host`, а не своим чтением.

Цена ошибки: лишнее чтение строк юнита каждым тактом в покое; строки, которых обход не прочитал, принятые за «режима
нет», — транзит стёрт из записи, и панель говорит «выключен» о работающем транзите.
"""
from __future__ import annotations

from dataclasses import replace

from ._make import lan_stand, probe, refusal


def test_the_step_does_not_read_the_unit_lines_itself(tmp_path):
    st, scene, _ = lan_stand(tmp_path)
    p = probe(scene)
    scene.gw_host.reset("env").raises("env", refusal("link.gw_env", "unavailable", "connect"))
    before = len(scene.gw_host.calls_of("env"))
    transit, checks = st.api.observe(p)
    assert len(scene.gw_host.calls_of("env")) == before, "шаг такта перечитал строки юнита"
    assert transit is not None and all(c.code != "transit" or c.ok is not None for c in checks)


def test_unit_lines_not_read_by_the_walk_keep_the_transit(tmp_path):
    st, scene, _ = lan_stand(tmp_path)
    before, _ = st.api.observe(probe(scene))
    transit, checks = st.api.observe(replace(probe(scene), env=None))
    assert before is not None and transit == before and st.api.state() == before
    assert [(c.code, c.ok, c.note.code if c.note else None) for c in checks] == [("transit", None, "unread")]
