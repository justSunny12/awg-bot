"""«Развернуть» только разворачивает: линк обвязки записан слотам, выключатель доступа не тронут; включает доступ
тот, кто просил развернуть, — вторым вызовом, после записи линка (как прежний выпуск: сначала линк, затем доступ).
После удачи тот же вызов сверяет наборы и правила.

Цена ошибки: после развёртывания и перезапуска агента линк обвязки пуст — доступ «не развёрнут», хотя скрипты
прошли; отказ записи линка, а доступ включён — развёртывание выглядит удачным и спит после перезапуска; копия с
выключенным доступом после восстановления на новый сервер включает его сама; включённый доступ после развёртывания
не работает до следующего такта сверки.
"""
from __future__ import annotations

import logging

import pytest

from awgbot.core.route.model import LINK
from awgbot.proto.errors import ApiError

from ._make import ON, World, slot

ENABLED_KEY = "app.routing.enabled"


def _enabled_puts(w):
    return [p for p in w.layers["routing"].conf.puts if p[0] == ENABLED_KEY]


def _after_the_job(w, n0: int) -> list[str]:
    ops = [op for op, _ in w.route.journal[n0:]]
    return ops[ops.index("route.provision_result") + 1:]


def _restored(make, on: bool):
    """Мир «после восстановления»: линк обвязки процессу известен, выключатель — из копии; слот с живым путём."""
    w = make(settings={ENABLED_KEY: on}, slots=[slot(1, preferred=True)])
    w.route.alive = {1}
    w.nat.reset("covers").answer("covers", True)
    return w


def test_provision_then_the_switch_writes_the_link_before_the_access(make):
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
        w.rt.enabled_put(True)
    assert w.slots.calls_of("base_link_put") == [{"link": LINK}]
    assert order == ["base_link_put", ENABLED_KEY], "доступ включён раньше записи линка обвязки"
    got = w.rt.engine()
    assert (got.provisioned, got.awake, got.enabled) == (True, False, True)


@pytest.mark.parametrize("base_link", ["awg-gw", None])
def test_provision_leaves_a_switched_off_access_off(make, base_link):
    w = make(settings={ENABLED_KEY: False}, base_link=base_link)
    with w.as_(1):
        w.rt.provision()
        got = w.rt.engine()
    assert _enabled_puts(w) == []
    assert (got.enabled, got.why) == (False, "disabled")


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
    assert _enabled_puts(w) == []


def test_a_good_provision_reconciles_a_switched_on_access_in_the_same_call(make):
    w = _restored(make, True)
    n0 = len(w.route.journal)
    with w.as_(1):
        w.rt.provision()
    assert "route.rules_put" in _after_the_job(w, n0), "правила не поставлены тем же вызовом"


def test_an_access_switched_off_while_the_job_runs_stays_off(make):
    w = _restored(make, True)
    wait = w.route._wait

    def wait_and_switch_off(id, seconds):
        w.rt.enabled_put(False)                     # администратор выключил, пока шло задание
        return wait(id=id, seconds=seconds)

    w.route.host.reset("job.wait").answer_with("job.wait", w.route._logged("job.wait", wait_and_switch_off))
    with w.as_(1):
        w.rt.provision()
        got = w.rt.engine()
    assert _enabled_puts(w) == [(ENABLED_KEY, False)]
    assert (got.enabled, got.why) == (False, "disabled")


def test_a_refused_reconcile_after_the_provision_is_a_log_line_not_a_refusal(make, caplog):
    w = _restored(make, True)
    w.route.refuse("route.rules_put")
    n0 = len(w.route.journal)
    with w.as_(1), caplog.at_level(logging.WARNING, logger="awgbot.agent.routing"):
        assert w.rt.provision() is None
    assert "route.rules_put" in _after_the_job(w, n0)
    assert [r for r in caplog.records if r.name == "awgbot.agent.routing" and r.levelno == logging.WARNING]
    assert w.rt.engine().provisioned is True
