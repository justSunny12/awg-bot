"""«Развернуть» записывает линк обвязки слотам до включения доступа — как прежний выпуск: сначала линк, затем доступ.

Цена ошибки: после развёртывания и перезапуска агента линк обвязки пуст — доступ «не развёрнут», хотя скрипты
прошли; отказ записи линка, а доступ включён — развёртывание выглядит удачным и спит после перезапуска.
"""
from __future__ import annotations

import pytest

from awgbot.core.route.model import LINK
from awgbot.proto.errors import ApiError

from ._make import ON, World

ENABLED_KEY = "app.routing.enabled"


def _enabled_puts(w):
    return [p for p in w.layers["routing"].conf.puts if p[0] == ENABLED_KEY]


def test_provision_writes_the_link_of_the_link_step_before_the_access(make):
    w = make(base_link=None)
    order: list[str] = []
    conf = w.layers["routing"].conf
    put = conf.put

    def put_seen(decl, value):
        order.append(decl.key)
        put(decl, value)

    conf.put = put_seen
    w.slots.reset("base_link_put").answer_with("base_link_put", lambda link: order.append("base_link_put"))
    with w.as_(1):
        w.rt.provision()
    assert w.slots.calls_of("base_link_put") == [{"link": LINK}]
    assert order == ["base_link_put", ENABLED_KEY], "доступ включён раньше записи линка обвязки"
    got = w.rt.engine()
    assert (got.provisioned, got.awake, got.enabled) == (True, False, True)


def test_after_a_restart_the_written_link_makes_the_layer_provisioned(make, tmp_path):
    w = make(base_link=None)
    with w.as_(1):
        w.rt.provision()
    link = w.slots.calls_of("base_link_put")[0]["link"]
    # новый процесс на тех же настройках: включённый доступ и линк обвязки, который записали слоты
    (tmp_path / "again").mkdir()
    again = World(tmp_path / "again", settings=dict(ON), base_link=link)
    got = again.rt.engine()
    assert (got.provisioned, got.awake) == (True, True)
    assert got.why != "not_provisioned"


def test_a_refused_link_write_refuses_the_provision_and_leaves_the_access_off(make):
    w = make(base_link=None)
    w.slots.reset("base_link_put").refuse("base_link_put", "failed", {"why": "conf", "os": "DUMMY"})
    with w.as_(1), pytest.raises(ApiError) as e:
        w.rt.provision()
    assert (e.value.name, e.value.data.get("why")) == ("failed", "base_link")
    assert e.value.data.get("os") == "DUMMY"
    assert _enabled_puts(w) == []
    got = w.rt.engine()
    assert (got.provisioned, got.enabled) == (False, False)


def test_a_repeated_provision_names_the_same_link(make):
    w = make(base_link=None)
    with w.as_(1):
        w.rt.provision()
        w.rt.provision()
    assert w.slots.calls_of("base_link_put") == [{"link": LINK}, {"link": LINK}]
    assert _enabled_puts(w) == [(ENABLED_KEY, True), (ENABLED_KEY, True)]
