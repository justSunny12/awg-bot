"""Договор updates без исполнения: состав операций, правила, роли сборки, порты, коды, настройки, события.

Цена ошибки: пользователь видит или запускает обновление сервера; «⬆️ Обновить» доступно с терминала мимо чата или
интерфейсу со своей ролью адаптера; ступени шлюза, фиксация и откат набора открываются с провода — чужая команда
откатывает сервер; гостевой экземпляр запускает установку на чужом хосте; событие обновлений выпускает не тот
модуль — очередь отвергает его в работе; «доступна» говорится на каждом такте, потому что отметка «один раз»
названа не так, как её ведёт модуль.
"""
from __future__ import annotations

import inspect
from typing import get_args

import pytest

from awgbot.agent.access.model import ADAPTERS, ADMINS, CHAT, Rule, table
from awgbot.agent.updates import api as updates_api
from awgbot.agent.updates import model as updates_model
from awgbot.proto.codec import MethodCodec
from awgbot.proto.errors import ApiError
from awgbot.proto.ops import kind_of, ops_of
from tests5.kit.events import shipped


@pytest.fixture(scope="module")
def rules() -> dict[str, Rule]:
    return {k.split(".", 1)[1]: v for k, v in table({"updates": updates_api.Api}).items()}


OPS = {"state", "available", "installed", "install", "releases", "pick", "gate", "asset_url", "check", "mute", "restart",
       "apply", "alive", "commit", "revert", "revert_ready", "rolled_take", "plan", "run", "gateways", "gateway",
       "running", "release", "gw_target", "fleet_start", "fleet_retry", "fleet_gw_retry"}
READS = {"state", "available", "installed", "install", "releases", "pick", "gate", "asset_url", "revert_ready", "plan",
         "run", "gateways", "gateway", "running", "release", "gw_target"}
SELF = {"state", "available", "installed", "install", "releases", "pick", "gate", "check", "mute", "restart", "apply",
        "alive", "commit", "revert", "revert_ready", "rolled_take"}


def test_the_contract_has_exactly_the_twenty_seven_operations():
    ops = ops_of(updates_api.Api, "updates")
    assert set(ops) == OPS
    assert {n for n in ops if kind_of(ops[n]) == "read"} == READS


def test_the_server_serves_all_the_gateway_only_its_own_install_and_the_guest_three_reads():
    """Набора на шлюзе нет (его ступень ведёт `gw.upd`); гостевой экземпляр установки не затевает."""
    assert updates_api.SERVED["server"] == OPS
    assert updates_api.SERVED["gateway"] == SELF, "набор попал в сборку шлюза или своя установка выпала"
    assert updates_api.SERVED["guest"] == {"state", "available", "installed"}, \
        "гостевому экземпляру открыта установка или набор"


def test_the_ticks_and_the_channel_words_are_not_operations():
    """Такты и слова канала шлюза — `jobs.py` и порт `slots.Rider`, а не операции для планировщика и слушателя;
    отметки сообщений — у бота; перехода на выпуск резервной копии нет."""
    gone = {"fleet_tick", "fleet_hello", "fleet_ack", "fleet_delivered", "tick_check", "on_start", "prev_sweep",
            "slot_drop", "reports_put", "reports_pop", "restart_wait_put", "restart_wait_pop", "fleet_message_put",
            "fleet_plan", "fleet_card", "fleet_progress", "release_plan", "release_fetch", "after_restore"}
    assert not set(ops_of(updates_api.Api, "updates")) & gone


@pytest.mark.parametrize("op", sorted(READS - {"releases", "pick", "gate", "revert_ready"}))
def test_reads_of_the_screen_are_for_the_admin_through_any_entry(rules, op):
    assert rules[op] == Rule(roles=ADMINS), f"updates.{op}: чтение открыто не только администратору"


@pytest.mark.parametrize("op", ["check", "mute", "restart", "fleet_start", "fleet_retry", "fleet_gw_retry"])
def test_buttons_are_for_the_admin_from_the_chat_and_closed_under_the_fence(rules, op):
    """Под ограждением кнопки не доходят до тела (`restart`, `fleet_gw_retry` — как в 4.2.0)."""
    assert rules[op] == Rule(roles=ADMINS, via=CHAT), f"updates.{op}: не только администратору из чата"


def test_the_life_mark_is_set_by_the_interface_loop_even_under_the_fence(rules):
    """Первый ответ Telegram ставит отметку жизни и на сервере без кворума — иначе сторож откатит обновление."""
    assert rules["alive"] == Rule(roles=ADAPTERS, via=CHAT, fenced=True)


@pytest.mark.parametrize("op", ["releases", "pick", "gate", "apply", "commit", "revert", "revert_ready", "rolled_take"])
def test_the_steps_of_a_gateway_and_of_the_server_are_internal(rules, op):
    """Ступень, фиксация и откат — модулям своего процесса (`gw.upd`, такт набора); с провода — никому."""
    assert rules[op] == Rule(), f"updates.{op} открыта с провода"


def test_alive_names_who_confirmed_by_three_codes():
    assert set(get_args(updates_model.AliveBy)) == {"telegram", "channel", "agent"}
    with pytest.raises(ApiError):
        MethodCodec(updates_api.Api.alive, owner="updates").decode_params({"reason": "probe"})


def test_apply_takes_a_release_an_optional_step_of_the_fleet_and_an_optional_goal():
    sig = inspect.signature(updates_api.Api.apply)
    assert list(sig.parameters) == ["self", "target", "hold", "goal"]
    assert sig.parameters["hold"].default == "" and sig.parameters["goal"].default == ""


def test_the_ports_hold_and_restarts():
    def names(proto: type) -> list[str]:
        return sorted(n for n, _ in inspect.getmembers(proto, inspect.isfunction) if not n.startswith("_"))
    assert names(updates_api.Hold) == ["held"]
    assert names(updates_api.Restarts) == ["ahead", "cancelled"]


# ── коды и типы ──────────────────────────────────────────────────────────────

def test_the_gate_names_five_reasons_and_no_version_of_the_other_role():
    """Внутри линии роли совместимы: сверки версии второй роли (`needs_gw`) нет."""
    assert set(get_args(updates_model.GateWhy)) == {"line", "older", "requires", "generation", "not_release"}
    assert "needs_gw" not in get_args(updates_model.FleetWhy)
    assert not {"needs_gw", "needs_gw_ver"} & set(updates_model.Plan.__dataclass_fields__)


def test_the_pair_hold_reasons_and_their_order_fields():
    assert set(get_args(updates_model.HeldWhy)) == {"away", "reserve_hosting", "reserve_waiting", "reserve_busy"}
    assert set(updates_model.Held.__dataclass_fields__) == {"why", "peer", "wait", "busy"}
    assert updates_model.AWAY == "away", "отказ «пары» назван не так, как отказ записи `WriteHeld`"


@pytest.mark.parametrize("name, value", [("INSTALLING", "installing"), ("OLDER", "older"), ("LINE", "line"),
                                         ("CHECK", "check"), ("NO_PREV", "no_prev"), ("ARCHIVE", "archive"),
                                         ("RESERVE_BUSY", "reserve_busy"), ("FETCH_FAILED", "fetch_failed"),
                                         ("RUNNING", "running"), ("NOTHING", "nothing"), ("CHANGED", "changed"),
                                         ("LINKS", "links"), ("GENERATION", "migration_generation")])
def test_the_refusal_codes(name, value):
    assert getattr(updates_model, name) == value


def test_the_fleet_gateway_carries_no_slot_facts_and_no_capability_flag():
    """Имя, подпись, «был на связи», бот — чтения слотов; «умеет команду» — возможности прежней стороны нет."""
    assert not {"name", "label", "seen", "bot", "upd"} & set(updates_model.FleetGw.__dataclass_fields__)
    assert "participant" in updates_model.FleetGw.__dataclass_fields__


def test_the_follow_command_goes_only_up():
    assert set(get_args(updates_model.CommandWhy)) == {"fleet", "catchup", "follow"}
    assert shipped().variants("evt_gateway_followed") == ("up",), "шлюз идёт за сервером вниз"


def test_a_tag_is_at_most_32_signs_on_the_wire():
    codec = MethodCodec(updates_api.Api.asset_url, owner="updates")
    assert codec.decode_params({"tag": "v" + "1" * 31})["tag"] == "v" + "1" * 31
    with pytest.raises(ApiError):
        codec.decode_params({"tag": "v" + "1" * 32})


# ── настройки ────────────────────────────────────────────────────────────────

def test_the_settings_and_their_defaults():
    by = {s.key: s.default for s in updates_model.SETTINGS}
    assert by == {"updates.poll_schedule": "day", "updates.poll_hour": 10, "updates.poll_minute": 0,
                  "updates.guard_minutes": 10, "updates.guard_boot_minutes": 5, "updates.repo": "justSunny12/awg-bot",
                  "updates.asset_name": "awg-bot.tgz", "updates.meta_asset_name": "awg-bot-release.json"}
    assert {s.file for s in updates_model.SETTINGS} == {"agent/updates.yaml"}


def test_the_schedule_has_no_never():
    """Расписания «никогда» нет: в файле оно читается как месяц."""
    assert set(updates_model.POLL_SCHEDULE.limits.choices) == {"day", "week", "month"}


def test_the_guard_window_bounds():
    assert (updates_model.GUARD_MINUTES.limits.lo, updates_model.GUARD_MINUTES.limits.hi) == (2, 60)
    assert (updates_model.GUARD_BOOT_MINUTES.limits.lo, updates_model.GUARD_BOOT_MINUTES.limits.hi) == (1, 30)


def test_the_repository_and_asset_names_need_a_restart():
    assert not any(s.hot for s in (updates_model.REPO, updates_model.ASSET, updates_model.META_ASSET))


# ── события ──────────────────────────────────────────────────────────────────

EVENTS = {"evt_softwareUpdate_available", "evt_softwareUpdate_applied", "evt_softwareUpdate_not_applied",
          "evt_softwareUpdate_rolled_back", "evt_softwareUpdate_prev_data_dropped",
          "evt_softwareUpdate_install_aborted", "evt_softwareUpdate_fleet_progress", "evt_gateway_catchup_failed",
          "evt_gateway_caught_up", "evt_gateway_followed", "evt_gateway_updated"}


def test_the_events_of_this_module():
    cat = shipped()
    assert {n for n in cat.names() if cat.owner(n) == "agent.updates"} == EVENTS
    assert cat.owner("evt_gateway_update_failed") != "agent.updates", \
        "«шлюз не обновился» выпускает сторона шлюза, ведущая ступень, а не набор"


def test_available_is_told_once_by_the_name_the_module_keeps():
    assert shipped()._records["evt_softwareUpdate_available"]["once"] == "updates.notified"


def test_the_rollback_by_the_guard_is_dropped_after_delivery_and_deduplicated_by_its_mark():
    rec = shipped()._records["evt_softwareUpdate_rolled_back"]
    assert (rec["after_ack"], rec["after_fail"]) == ("updates.rolled_told", "updates.rolled_told")
    assert rec["fields"]["mark"] == "moment", "метка отката — момент, а не строка"
    assert "agent_down" in rec["fields"]


def test_the_result_of_the_own_update_is_shown_once_after_delivery():
    for kind in ("evt_softwareUpdate_applied", "evt_softwareUpdate_not_applied", "evt_gateway_updated"):
        assert shipped()._records[kind]["after_ack"] == "updates.result_shown", kind


def test_the_fleet_progress_is_one_live_message_closed_by_its_result():
    cat = shipped()
    rec = cat._records["evt_softwareUpdate_fleet_progress"]
    assert rec["live"] == "fleet:{run}"
    assert set(cat.variants("evt_softwareUpdate_fleet_progress")) == {"started", "step", "rolling_back", "done",
                                                                        "rolled_back", "rollback_failed"}
    ends = {v for v, body in rec.get("variant", {}).items() if body.get("live_end")}
    assert ends == {"done", "rolled_back", "rollback_failed"}


def test_the_catchup_failure_reason_is_a_code_with_the_system_text_beside():
    f = shipped().fields("evt_gateway_catchup_failed", "retry")
    assert f["reason"] == "reason_code" and f["os"] == "os_text?"


def test_the_install_abort_has_three_variants_and_no_reason_text():
    cat = shipped()
    assert set(cat.variants("evt_softwareUpdate_install_aborted")) == {"partial", "reverted", "reverted_with_data"}
    assert "reason" not in cat.fields("evt_softwareUpdate_install_aborted", "partial")
