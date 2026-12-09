"""Свои списки в такте берут режим VPN-транзита из обхода `gw.host`: шаг такта — из `probe.env`, шаг после такта —
режимом, который монитор принёс из того же обхода; без режима шаг читает строки юнита сам, один раз.

Цена ошибки: два-три лишних чтения строк юнита каждым тактом в покое; строки, которых обход не прочитал, принятые за
«транзит выключен», — панель говорит «синхронизация выключена», а запись сверки стирается.
"""
from __future__ import annotations

from dataclasses import replace

import pytest

from ._make import own_stand, refusal


def _env_reads(scene) -> int:
    return len(scene.gw_host.calls_of("env"))


def test_the_tick_step_does_not_read_the_unit_lines_itself(tmp_path):
    st, scene, _ = own_stand(tmp_path)
    p = scene.probe()
    scene.gw_host.reset("env").raises("env", refusal("link.gw_env"))
    before = _env_reads(scene)
    own, checks = st.api.observe(p)
    assert _env_reads(scene) == before, "шаг такта перечитал строки юнита"
    assert own.active and all(c.note is None or c.note.code != "unread" for c in checks)


def test_unit_lines_not_read_by_the_walk_keep_the_last_state(tmp_path):
    st, scene, _ = own_stand(tmp_path)
    before, _ = st.api.observe(scene.probe())
    own, checks = st.api.observe(replace(scene.probe(), env=None))
    assert before.active and own == before and st.api.state() == before, "«не узнать» принято за «выключено»"
    assert [(c.code, c.ok, c.note.code if c.note else None) for c in checks] == [("own_lists", None, "unread")]


@pytest.mark.parametrize("mode", [True, False])
def test_the_after_step_with_the_mode_of_the_walk_reads_no_unit_lines(tmp_path, mode):
    st, scene, _ = own_stand(tmp_path)
    scene.gw_host.reset("env").raises("env", refusal("link.gw_env"))
    before = _env_reads(scene)
    st.api.tick(mode)
    assert _env_reads(scene) == before, "шаг после такта перечитал строки юнита при данном режиме"
    if not mode:
        assert scene.calls("lan.domain_print") == [], "транзит выключен, а файлы сверяются"


def test_the_after_step_without_a_mode_reads_the_unit_lines_once(tmp_path):
    st, scene, _ = own_stand(tmp_path)
    before = _env_reads(scene)
    st.api.tick(None)
    assert _env_reads(scene) - before == 1
