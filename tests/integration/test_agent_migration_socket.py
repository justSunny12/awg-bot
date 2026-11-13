"""Модуль переезда на сокете агента и его договор над настоящим прежним слоем: чтения
отвечают администратору типами договора, действия и шаги «модуль — модулю» с провода
закрыты; операции договора над теми же телами и портами, что у прежнего слоя, отвечают
типами договора, а прежние методы — прежними объектами.

Цена ошибки: включение или завершение переезда, открытое терминалу мимо доводки
прежнего слоя (уведомления, перезапуск после повышения интерфейса), — устройства
перестают работать без слова человеку; двойник с провода — устройство без выдачи; чтение
не типом договора — команда терминала падает на кодеке.
"""
from __future__ import annotations

import pytest

from awgbot.agent import serve
from awgbot.agent.migration import api as migration_api
from awgbot.agent.migration import model as mm
from awgbot.agent.migration._common import MigrationProgress, MigrationStart
from awgbot.proto.codec import MethodCodec
from awgbot.proto import events as ev
from awgbot.proto.dispatch import Session
from awgbot.proto.frame import Meta, Request
from awgbot.proto.ops import ops_of
from tests import eventto
from tests.integration._migration_common import _seen, _twin

pytestmark = pytest.mark.integration

ROOT = "cli:root"
OWN = {"watch": {}, "greeting": {"device": 1}, "birth_twin": {"device": 1}, "restart_done": {}, "promoted_pop": {}}


def _ask(d, method: str, params: dict | None = None, *, idem: str | None = None):
    s = Session("cli")
    s.part, s.greeted = "cli", True
    return d.handle(s, Request(method, params or {}, Meta(ROOT, idem=idem), 1))[0]


def _decoded(op: str, wire):
    return MethodCodec(ops_of(migration_api.Api, "migration")[op], owner="migration").decode_result(wire)


def test_the_module_is_on_the_socket(services):
    assert "migration" in {name for name, _api, _impl in serve.modules(services.agent)}
    d = serve.dispatcher(services.agent)
    assert {n for n in d.ops if n.startswith("migration.")} == {
        f"migration.{n}" for n in ops_of(migration_api.Api, "migration")}


def test_the_state_reads_to_the_administrator_as_the_contract_type(services, mig):
    services.ensure_admin_client()
    got = _ask(serve.dispatcher(services.agent), "migration.state")
    assert got.error is None, got
    assert _decoded("state", got.result) == mm.MigrationState(stage="prepared", blocked="prepared")


def test_the_start_is_closed_on_the_wire(services, mig, make_active_client):
    services.ensure_admin_client()
    c = make_active_client(name="c", tg_id=7401)
    _seen(services, services.add_device(c.id, "DUMMY").device_id, ago_days=1)
    got = _ask(serve.dispatcher(services.agent), "migration.start", idem="k-start")
    assert got.error is not None and got.error.name == "unknown_op", got
    assert not services.migration_running() and not services.db.twins_by_origin(), "переезд включён с провода"


@pytest.mark.parametrize("op", sorted(OWN))
def test_the_steps_for_the_neighbours_are_closed_on_the_wire(services, op):
    services.ensure_admin_client()
    got = _ask(serve.dispatcher(services.agent), f"migration.{op}", OWN[op], idem=f"k-{op}")
    assert got.error is not None and got.error.name in ("denied", "unknown_op"), got


def test_the_contract_runs_the_same_bodies_as_the_previous_layer(services, mig, make_active_client, monkeypatch):
    """Включение, готовность, такт и завершение договором — над настоящими портами
    прежнего слоя; прежние методы рядом отвечают прежними объектами."""
    from awgbot.common import config, settings
    monkeypatch.setattr(settings, "set_value", lambda k, v: [k])
    monkeypatch.setattr(services, "_retire_interface", lambda name: None)
    m = services.agent.migration
    c = make_active_client(name="c", tg_id=7402)
    dev = services.add_device(c.id, "DUMMY")
    _seen(services, dev.device_id, ago_days=1)
    preview = m.start_preview()
    assert preview == mm.StartPreview(profiles=1, devices=1, create=1)
    assert services.migration_start_preview() == (1, 1, 1)
    started = m.start()
    assert started == mm.Started(started=True, born=1, already=0, devices=1, profiles=1, failed=[])
    assert isinstance(services.migration_start(), MigrationStart), "прежний метод — прежний итог"
    assert m.state() == mm.MigrationState(stage="running", blocked="running")
    assert m.progress() == mm.Progress(0, 1, 0, 1, complete=False)
    assert isinstance(services.migration_progress(), MigrationProgress)
    twin = _twin(services, dev.device_id)
    _seen(services, twin.id)
    assert m.moved_devices() == [twin.id] and m.greeting(twin.id) == mm.Moved(profile=c.id, device="DUMMY")
    [hello] = eventto.fresh(services, lambda: services.migration_greeting(services.db.get_device(twin.id)))
    assert hello.kind == ev.evt_migration_device_moved and eventto.accounts(services, hello) == [7402]
    assert m.watch().ready == mm.Progress(1, 1, 1, 1, complete=True)
    assert eventto.fresh(services, services.migration_ready_alerts) == [], "готовность доложена второй раз"
    assert m.finish() == mm.Finished(pairs=1, dropped=[], failed=[])
    assert m.promoted_pop() == config.MIGRATION_INTERFACE and services.agent.migration.promoted_pop() == ""


def test_after_the_previous_readiness_report_the_contract_tick_does_not_report_it_again(services, mig,
                                                                                        make_active_client):
    """Такт договора и доклад прежнего слоя снимают одну отметку: кто первый, тот и доложил."""
    m = services.agent.migration
    c = make_active_client(name="c", tg_id=7403)
    dev = services.add_device(c.id, "DUMMY")
    _seen(services, dev.device_id, ago_days=1)
    assert m.start().started
    _seen(services, _twin(services, dev.device_id).id)
    assert len(eventto.fresh(services, services.migration_ready_alerts, ev.evt_migration_ready)) == 1
    assert m.watch().ready is None, "готовность доложена второй раз"


def test_finish_while_not_running_is_refused_over_the_real_ports(services, mig):
    from awgbot.proto.errors import ApiError
    with pytest.raises(ApiError) as e:
        services.agent.migration.finish()
    assert e.value.name == "failed" and e.value.data["why"] == mm.NOT_RUNNING
