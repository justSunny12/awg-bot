"""Шаг такта сервисов берёт строки юнита из обхода `gw.host`, а не своим чтением.

Цена ошибки: лишнее чтение строк юнита каждым тактом в покое; строки, которых обход не прочитал, принятые за
«подсетей нет», — SMB в туннеле «выключен» на панели при работающем.
"""
from __future__ import annotations

from dataclasses import replace

from ._make import refusal, svc_stand


def test_the_step_does_not_read_the_unit_lines_itself(tmp_path):
    st, scene, _ = svc_stand(tmp_path)
    p = scene.probe()
    scene.gw_host.reset("env").raises("env", refusal("link.gw_env", "unavailable", "connect"))
    before = len(scene.gw_host.calls_of("env"))
    smb, checks = st.api.observe(p)
    assert len(scene.gw_host.calls_of("env")) == before, "шаг такта перечитал строки юнита"
    assert smb is not None and smb.active
    assert all(c.note is None or c.note.code != "unread" for c in checks)


def test_unit_lines_not_read_by_the_walk_keep_the_last_state(tmp_path):
    st, scene, _ = svc_stand(tmp_path)
    before, _ = st.api.observe(scene.probe())
    smb, checks = st.api.observe(replace(scene.probe(), env=None))
    assert before is not None and before.active and smb == before
    assert [(c.code, c.ok, c.note.code if c.note else None) for c in checks] == [("smb_own", None, "unread")]
