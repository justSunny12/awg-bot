"""Режим VPN-транзита читается один раз на дело: отложенный канон в шаге после такта берёт режим шага, применение
канона — одно чтение строк юнита; в покое при открытом канале шаг после такта не ходит к службе хоста дважды.

Цена ошибки: лишние чтения строк юнита каждым тактом, пока канон отложен (помощник старого образца), и до трёх
чтений на одно применение канона; отложенный канон, снятый или применённый по режиму, которого шаг не видел.
"""
from __future__ import annotations

from collections import Counter

import pytest

from ._make import Scene, handler, own_set, own_stand, refusal, synced


def _env_reads(scene: Scene) -> int:
    return len(scene.gw_host.calls_of("env"))


def _deferred(part, scene: Scene) -> None:
    """Канон отложен: помощник старого образца; затем помощник обновился."""
    scene.own_sync = False
    handler(part, "own_set")(own_set({"a.example.org": "vpn"}, ver=1, upto=("", 0)))
    assert scene.calls("lan.domain_sync") == []
    scene.own_sync = True


def test_a_deferred_canon_takes_the_mode_of_the_step(tmp_path):
    st, scene, part = own_stand(tmp_path)
    _deferred(part, scene)
    scene.gw_host.reset("env").raises("env", refusal("link.gw_env"))
    before = _env_reads(scene)
    st.api.tick(True)
    assert len(scene.calls("lan.domain_sync")) == 1, "отложенный канон не применён при включённом транзите"
    assert _env_reads(scene) == before, "отложенный канон перечитал режим, который шаг уже знает"


def test_a_deferred_canon_is_dropped_by_the_mode_of_the_step_without_a_read(tmp_path):
    st, scene, part = own_stand(tmp_path)
    _deferred(part, scene)
    scene.gw_host.reset("env").raises("env", refusal("link.gw_env"))
    before = _env_reads(scene)
    st.api.tick(False)
    assert _env_reads(scene) == before, "шаг с данным режимом перечитал строки юнита"
    scene.gw_host.reset("env").answer_with("env", scene.env)
    st.api.tick(True)
    assert scene.calls("lan.domain_sync") == [], "транзит выключен — отложенный канон должен был уйти"


def test_applying_a_canon_reads_the_unit_lines_once(tmp_path):
    st, scene, part = own_stand(tmp_path)
    before = _env_reads(scene)
    handler(part, "own_set")(own_set({"a.example.org": "vpn"}, ver=1, upto=("", 0)))
    assert len(scene.calls("lan.domain_sync")) == 1
    assert _env_reads(scene) - before == 1, "применение канона читает режим больше одного раза"


@pytest.mark.parametrize("mode", [True, False])
def test_at_rest_with_the_channel_open_the_after_step_reads_each_thing_at_most_once(tmp_path, mode):
    st, scene, part = own_stand(tmp_path, Scene(online=True))
    synced(st, scene, part, {"a.example.org": "vpn"})
    host, env = len(scene.journal), _env_reads(scene)
    st.api.tick(mode)
    got = Counter(scene.ops()[host:])
    assert _env_reads(scene) == env, "шаг с данным режимом перечитал строки юнита"
    assert all(n == 1 for n in got.values()), f"повтор чтения службы хоста: {dict(got)}"
