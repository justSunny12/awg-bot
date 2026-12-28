"""Ресурсы хоста в такте монитора шлюза: одно чтение хоста на такт — и для ресурсов, и для температуры платы; замер
пишется одной транзакцией с фактами обхода; от исхода обхода и от ожидания обвязки он не зависит.

Цена ошибки: вторая запись за такт — износ карты памяти шлюза; замер, пропавший вместе с сорвавшимся обходом, —
перегруженный шлюз молчит именно тогда, когда на нём всё ломается; замер, записанный дважды, — тревога вдвое раньше.
"""
from __future__ import annotations

import pytest

from ._db import neighbour_write, other_write, scratch
from ._make import mon_stand, refusal, tick, warm


def _host_ops(scene) -> list[str]:
    return [o for o in scene.ops("health") if o in ("health.taken", "health.observed")]


def test_the_reading_of_the_tick_is_recorded_and_given_to_the_hardware(tmp_path):
    st, scene = mon_stand(tmp_path)
    warm(st, scene)
    tick(st, scene)
    assert _host_ops(scene) == ["health.taken", "health.observed"]
    (put,), (hw,) = scene.args_of("health", "observed"), scene.args_of("health", "hardware")
    assert put["taken"].resources.at == scene.clock.moment()
    assert hw["taken"] is put["taken"], "железо такта мерят вторым чтением хоста"


def test_the_walk_and_the_resources_are_one_commit_under_the_write_lock(tmp_path):
    """Замок записи — до первой строки фактов обхода: их запись сверяет под ним отпечатки с транзакцией применения."""
    st, scene = mon_stand(tmp_path)
    warm(st, scene)
    tick(st, scene)                              # счётчики серий монитора дошли до потолка: своей записи у него нет
    scratch(st)
    other: list[str] = []

    def walk(_a) -> None:
        other.append(other_write(st, "channel"))
        neighbour_write(st, "gw.host")
    scene.listeners[("gw.host", "observed")] = walk
    scene.listeners[("health", "observed")] = lambda _a: neighbour_write(st, "health")
    before = st.kernel.commits
    tick(st, scene)
    assert st.kernel.commits - before == 1, "факты обхода и ресурсы хоста — не одна запись"
    assert other and other[0], "факты обхода пишутся без замка записи с первой строки"


@pytest.mark.parametrize("fail", ["probe", "observed"])
def test_a_failed_walk_does_not_lose_the_resources(tmp_path, fail):
    st, scene = mon_stand(tmp_path)
    warm(st, scene)
    scratch(st)
    scene.listeners[("health", "observed")] = lambda _a: neighbour_write(st, "health")
    scene.gwhost.reset(fail).raises(fail, RuntimeError("DUMMY walk failed"))
    before = st.kernel.commits
    with pytest.raises(RuntimeError, match="DUMMY walk failed"):
        tick(st, scene)
    assert _host_ops(scene) == ["health.taken", "health.observed"]
    assert st.kernel.commits - before == 1, "замер ресурсов пропал вместе с обходом"


def test_a_failed_joint_write_puts_the_same_reading_once(tmp_path):
    """Откат снял замер вместе с фактами обхода — он пишется ещё раз тем же чтением, а не новым."""
    st, scene = mon_stand(tmp_path)
    warm(st, scene)
    scratch(st)
    calls: list[object] = []

    def put(a) -> None:
        neighbour_write(st, "health")
        calls.append(a["taken"])
        if len(calls) == 1:
            raise RuntimeError("DUMMY write failed")
    scene.listeners[("health", "observed")] = put
    before = st.kernel.commits
    with pytest.raises(RuntimeError):
        tick(st, scene)
    assert len(calls) == 2 and calls[0] is calls[1] and scene.ops().count("health.taken") == 1
    assert st.kernel.commits - before == 1


def test_a_resource_write_refused_after_a_failed_walk_does_not_hide_the_cause(tmp_path):
    st, scene = mon_stand(tmp_path)
    warm(st, scene)
    scene.gwhost.reset("probe").raises("probe", RuntimeError("DUMMY walk failed"))
    scene.health.reset("observed").raises("observed", ValueError("DUMMY base"))
    with pytest.raises(RuntimeError, match="DUMMY walk failed"):
        tick(st, scene)


def test_a_silent_host_service_records_no_resources_and_the_tick_goes_on(tmp_path):
    st, scene = mon_stand(tmp_path)
    warm(st, scene)
    scene.health.reset("taken").raises("taken", refusal("host.metrics"))
    tick(st, scene)
    assert "health.observed" not in scene.ops(), "замера нет, а запись пошла"
    assert "gw.host.observed" in scene.ops() and st.api.state().at == scene.clock.moment()
    assert scene.args_of("health", "hardware")[0]["taken"] is None, "температуру не спросили заново"


def test_refresh_and_a_live_state_neither_take_nor_record_the_resources(tmp_path):
    st, scene = mon_stand(tmp_path)
    warm(st, scene)
    st.api.refresh()
    st.api.state(live=True)
    assert _host_ops(scene) == [], "серии ресурсов двигает не только такт"


def test_the_resources_do_not_wait_for_the_plumbing(tmp_path):
    """Первый такт ждёт обвязку до 15 минут и опрашивает её раз в пять секунд — ресурсы идут своим периодом."""
    st, scene = mon_stand(tmp_path)
    scene.link_unit = "activating"
    tick(st, scene, 1)
    assert _host_ops(scene) == [], "замер раньше своего периода"
    tick(st, scene, 2.5)
    assert _host_ops(scene) == ["health.taken", "health.observed"]
    tick(st, scene, 5 / 60)
    assert len(_host_ops(scene)) == 2, "ресурсы мерят каждым опросом обвязки"
    tick(st, scene, 3.1)
    assert len(_host_ops(scene)) == 4
    assert "gw.host.probe" not in scene.ops()
