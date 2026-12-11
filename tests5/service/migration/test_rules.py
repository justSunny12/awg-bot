"""Договор migration без исполнения: состав операций, правила, роли сборки, порты, коды, настройки, события.

Цена ошибки: пользователь включает или завершает переезд профилей; переезд затевается с терминала мимо чата;
модуль переезда попадает в сборку шлюза; «интерфейс стал
основным» говорит бот по прежнему мосту, а не агент; модуль снова пишет настройки второго интерфейса, которые
держит `peers`; событие переезда выпускает не тот модуль — очередь отвергает его в работе.
"""
from __future__ import annotations

import inspect

import pytest

from awgbot.agent.access.model import ADMINS, CHAT, Rule, table
from awgbot.agent.migration import api as migration_api
from awgbot.agent.migration import model as migration_model
from awgbot.proto import events_load as el
from awgbot.proto.ops import kind_of, ops_of
from tests5.kit.events import shipped


@pytest.fixture(scope="module")
def rules() -> dict[str, Rule]:
    return {k.split(".", 1)[1]: v for k, v in table({"migration": migration_api.Api}).items()}


READS = {"state", "generation", "progress", "members", "orphans", "prepare_plan", "start_plan", "finish_plan"}
ACTS = {"prepare", "start", "cancel", "finish"}


def test_the_contract_has_exactly_the_twelve_operations():
    ops = ops_of(migration_api.Api, "migration")
    assert set(ops) == READS | ACTS
    assert {n for n in ops if kind_of(ops[n]) == "read"} == READS


def test_the_server_serves_all_the_gateway_nothing():
    assert migration_api.SERVED["server"] == READS | ACTS
    assert migration_api.SERVED["gateway"] == frozenset(), "переезд попал в сборку шлюза"


def test_the_ticks_and_ports_are_not_operations():
    """Наблюдение, первое рукопожатие, рождение двойника, перезапуск и «интерфейс стал основным» — такты, порт
    `devices.Relocation` и шаги старта, а не операции."""
    gone = {"watch", "greeting", "birth_twin", "restart_done", "promoted_pop", "orphan_names", "available", "running",
            "generation_driven", "blocked_reason", "migratable", "ready", "promote", "retire_interface",
            "prune_old_kernel_builds", "restart_pending", "pending", "overview", "profile_devices", "profile_progress",
            "moved_devices", "dedup_twins", "start_preview", "finish_preview", "prepare_preview"}
    assert not set(ops_of(migration_api.Api, "migration")) & gone


@pytest.mark.parametrize("op", sorted(READS))
def test_reads_are_for_the_admin_through_any_entry(rules, op):
    assert rules[op] == Rule(roles=ADMINS), f"migration.{op}: чтение открыто не только администратору"


@pytest.mark.parametrize("op", sorted(ACTS))
def test_the_lever_is_for_the_admin_from_the_chat(rules, op):
    """Подготовка второго интерфейса — тоже из чата (прежде ходила мостом)."""
    assert rules[op] == Rule(roles=ADMINS, via=CHAT), f"migration.{op}: не только администратору из чата"


def test_prepare_takes_an_optional_port_and_a_subnet_prefix():
    sig = inspect.signature(migration_api.Api.prepare)
    assert list(sig.parameters) == ["self", "port", "subnet_prefix"]
    for op in (migration_api.Api.prepare, migration_api.Api.prepare_plan):
        assert [p.default for p in list(inspect.signature(op).parameters.values())[1:]] == [None, None]


def test_no_port_asks_about_a_pair_of_servers():
    assert not hasattr(migration_api, "Hold") and not hasattr(migration_api, "Restarts")


# ── коды и типы ──────────────────────────────────────────────────────────────

def test_the_reasons_of_the_pair_are_gone():
    for name in ("Held", "HeldWhy", "AWAY", "HOSTING", "RESERVE_BUSY", "PeerName"):
        assert not hasattr(migration_model, name), f"тип или код пары {name} вернулся в договор переезда"


def test_the_state_names_the_window_interface_and_the_restart():
    f = migration_model.MigrationState.__dataclass_fields__
    assert {"stage", "window", "restart", "restart_at"} == set(f), "в состоянии — факт хоста или повтор стадии"
    assert not hasattr(migration_model, "Side")
    assert "subnet_free" in migration_model.PreparePlan.__dataclass_fields__
    assert "aim" in migration_model.Generation.__dataclass_fields__


def test_finished_carries_what_the_bot_did_itself_before():
    """Перезапуск через минуту и «ядро ждёт» — в ответе `finish`, а не составным действием бота."""
    f = migration_model.Finished.__dataclass_fields__
    assert {"promoted", "restart_at", "generation_next", "failed", "dropped", "pairs"} <= set(f)


def test_the_restart_comes_a_minute_after_the_finish():
    assert migration_model.RESTART_AFTER_S == 60


@pytest.mark.parametrize("name, value", [("BLOCKED", "blocked"), ("NOT_PREPARED", "not_prepared"),
                                         ("NOT_RUNNING", "not_running"), ("PORT", "port"), ("SUBNET", "subnet"),
                                         ("SCRIPT", "script"), ("PEER", "peer"), ("RESOLVER", "resolver"),
                                         ("NO_NAME", "no_name")])
def test_the_refusal_codes(name, value):
    assert getattr(migration_model, name) == value


def test_there_is_no_settings_refusal_and_no_guest_code():
    """Второй интерфейс записан строкой `peers`: настроек переезда модуль не пишет — отказа «ключи не
    записались» нет; гостевой отказ — у диспетчера."""
    assert not hasattr(migration_model, "SETTINGS_FAILED") and not hasattr(migration_model, "GUEST")
    assert "settings" not in {getattr(migration_model, n) for n in dir(migration_model) if n.isupper()
                              and isinstance(getattr(migration_model, n), str)}


def test_names_and_dead_codes_are_gone_from_the_contract():
    """Устройство в ответах — номером записи; занятость — `busy`, а не код `failed`."""
    for name in ("DeviceName", "ProfileProgress", "Change", "ProfileRow", "DeviceRow", "Overview", "StartPreview",
                 "FinishPreview", "PreparePreview", "Orphan", "Name", "Blocked", "BUSY", "PREPARING", "NO_DEVICE",
                 "CONFLICT"):
        assert not hasattr(migration_model, name), f"{name} вернулся в договор переезда"
    assert set(migration_model.Member.__dataclass_fields__) == {"device", "profile", "gateway", "moved", "seen"}


# ── настройки ────────────────────────────────────────────────────────────────

def test_one_setting_the_watch_period_of_twenty_seconds():
    """Ключей второго интерфейса (`app.awg.migration_interface`, `migration_subnet_prefix`) у модуля нет."""
    assert [(s.key, s.default) for s in migration_model.SETTINGS] == [("app.scheduler.migration_watch_seconds", 20)]
    assert migration_model.WATCH_S.file == "agent/schedule.yaml"


# ── события ──────────────────────────────────────────────────────────────────

EVENTS = {"evt_migration_device_moved", "evt_migration_ready", "evt_migration_needed", "evt_migration_promoted"}


def test_the_events_of_this_module():
    cat = shipped()
    assert {n for n in cat.names() if cat.owner(n) == "agent.migration"} == EVENTS


def test_the_ready_composition_is_told_once_by_the_name_the_module_keeps():
    assert shipped()._records["evt_migration_ready"]["once"] == "migration.ready"


def test_the_moved_device_is_told_to_whoever_holds_its_config():
    assert set(shipped().audience("evt_migration_device_moved")) == {"user", "holder"}
    assert shipped().fields("evt_migration_device_moved") == {"device": "device"}


def test_the_promoted_interface_is_told_to_the_admin_with_its_resolver():
    cat = shipped()
    assert cat.audience("evt_migration_promoted") == ("admin",)
    assert cat.fields("evt_migration_promoted") == {"interface": "str", "dns": "address?", "former": "ifname?"}


def test_the_kernel_waits_variants():
    assert set(shipped().variants("evt_migration_needed")) == {"interface_pending", "ready"}


def test_each_variant_of_the_kernel_wait_has_its_own_button():
    """Ждёт интерфейса — только подготовка, готово — только начало: кнопки на вариантах, у записи своих нет."""
    record = el.catalog()["evt_migration_needed"]
    assert record.resolved("interface_pending").actions == ("do:migration_prepare",)
    assert record.resolved("ready").actions == ("do:migration_start",)
    assert record.resolved("").actions == ()
