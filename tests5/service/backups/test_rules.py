"""Договор backups без исполнения: состав операций, правила, роли, порты, коды, настройки, каталог, реестр.

Цена ошибки: восстановление открывается с терминала или чужой роли мимо чата; копия попадает в сборку шлюза; возвращаются коды разбора копий 4.x и перехода на выпуск
копии (путь понижения через восстановление); фраза копий уходит в журнал; событие копий
выпускает не тот модуль — очередь отвергает его в работе.
"""
from __future__ import annotations

import dataclasses
import inspect
import tomllib
from pathlib import Path
from typing import get_args

import pytest

import awgbot.proto as proto_pkg
from awgbot.agent.access.model import ADAPTERS, ADMINS, CHAT, ON_HOST, Rule, table
from awgbot.agent.backups import _accept, _crypto
from awgbot.agent.backups import api as backups_api
from awgbot.agent.backups import model as m
from awgbot.proto.ops import kind_of, ops_of, time_ms
from awgbot.common import timeouts
from tests5.kit.events import shipped

OPS = {"state", "open", "restore_ready", "phrase_set", "make", "delivered", "inspect", "restore", "restore_drop"}
READS = {"state", "open", "restore_ready"}


@pytest.fixture(scope="module")
def rules() -> dict[str, Rule]:
    return {k.split(".", 1)[1]: v for k, v in table({"backups": backups_api.Api}).items()}


def test_the_contract_has_exactly_the_nine_operations():
    ops = ops_of(backups_api.Api, "backups")
    assert set(ops) == OPS, "состав операций копий не тот, что в договоре"
    assert {n for n in ops if kind_of(ops[n]) == "read"} == READS


def test_only_the_server_runs_backups():
    """У шлюза копий нет вовсе (единая копия — у сервера)."""
    assert backups_api.SERVED["server"] == OPS
    assert backups_api.SERVED["gateway"] == frozenset(), "копии попали в сборку шлюза"


@pytest.mark.parametrize("op", ["state", "open"])
def test_reads_are_for_the_admin_through_any_entry(rules, op):
    assert rules[op] == Rule(roles=ADMINS), f"backups.{op}: чтение открыто не только администратору"


@pytest.mark.parametrize("op", ["phrase_set", "make"])
def test_the_phrase_and_a_new_copy_go_only_from_the_chat(rules, op):
    """С терминала фразу и снятие копии не трогают: вход — только чат бота."""
    assert rules[op] == Rule(roles=ADMINS, via=CHAT), f"backups.{op}: не только администратору из чата"


@pytest.mark.parametrize("op", ["inspect", "restore_ready", "restore", "restore_drop"])
def test_restore_is_open_to_the_terminal_of_the_host_before_the_admin(rules, op):
    """Восстановление на новом сервере — главный аварийный путь: терминал хоста зовёт его и до назначения
    администратора; чужой роли и чужому входу оно по-прежнему закрыто."""
    assert rules[op] == Rule(roles=ADMINS, via=ON_HOST, unclaimed=True), f"backups.{op}: не открыто терминалу хоста"


def test_delivery_is_closed_by_the_admin_or_the_interface_cycle(rules):
    """Доставку копии подтверждает и цикл интерфейса (`adapter:`), а не только нажавший."""
    assert rules["delivered"] == Rule(roles=ADMINS | ADAPTERS, via=CHAT)


@pytest.mark.parametrize("op", ["make", "inspect", "restore"])
def test_long_operations_are_of_the_script_class(op):
    """Снятие, осмотр и запуск ходят к службе хоста и на диск — потолок класса «скрипт»."""
    fn = ops_of(backups_api.Api, "backups")[op]
    assert time_ms(fn) == timeouts.CLASS_MS["script"], f"backups.{op}: класс времени не «скрипт»"


@pytest.mark.parametrize("op", ["phrase_set", "delivered", "restore_drop"])
def test_instant_actions_are_not_of_the_script_class(op):
    fn = ops_of(backups_api.Api, "backups")[op]
    assert time_ms(fn) != timeouts.CLASS_MS["script"], f"backups.{op}: мгновенная операция в классе «скрипт»"


def test_signatures_carry_no_release_switch_and_no_marks():
    """Восстановление выпуск не меняет: аргумента выпуска у `restore` нет."""
    sig = {n: list(inspect.signature(f).parameters)[1:] for n, f in ops_of(backups_api.Api, "backups").items()}
    assert sig["restore"] == ["fp"] and sig["restore_ready"] == ["fp"] and sig["restore_drop"] == ["fp"]
    assert sig["delivered"] == ["made_at", "refused"]
    assert sig["inspect"] == ["blob", "filename", "phrase"]
    assert inspect.signature(backups_api.Api.inspect).parameters["phrase"].default is None, \
        "фраза осмотра обязательна — чат без неё копию не осмотрит"
    assert sig["make"] == [] and sig["phrase_set"] == ["phrase"]
    assert inspect.signature(backups_api.Api.delivered).parameters["refused"].default is False


def test_no_port_asks_about_a_pair_of_servers():
    """Без пары вопрос «мешает ли пара» всегда отвечается «нет» — вопроса и порта нет."""
    assert not hasattr(backups_api, "Hold") and not hasattr(backups_api, "Pair")


# ── типы и коды ──────────────────────────────────────────────────────────────

def test_the_phrase_is_at_least_eight_characters():
    assert m.PHRASE_MIN == 8


def test_the_pair_and_the_merge_of_the_return_are_gone():
    for name in ("Held", "HeldWhy", "AWAY", "HOSTING", "WAITING", "RESERVE_BUSY", "MergeReport", "LostRow",
                 "UNRULED", "ORPHANS", "Episode", "DbPath", "PeerName"):
        assert not hasattr(m, name), f"тип или код пары {name} вернулся в договор копий"
    assert get_args(m.BusyKind) == ("join", "rekey"), "копия снова ждёт приглашения пары"
    assert "reserve" not in get_args(m.EventKind), "событие копии о ключах пары вернулось"


def test_the_restore_codes_know_newer_and_no_release_switch():
    """Перехода на выпуск копии нет: ни `step_failed`, ни кодов скачивания выпуска; копия новее — `newer`."""
    codes = set(get_args(m.RestoreCode))
    assert "newer" in codes and "busy" in codes
    assert not codes & {"step_failed", "release", "github_down", "no_release", "kernel", "code_swap",
                        "fetch_failed"}, "вернулись коды перехода на выпуск копии"
    assert codes == {"", "busy", "open", "decrypt", "unpack", "not_backup", "label", "newer", "plan", "awg_dir",
                     "stop", "copy_lost", "merge", "prepare", "blocks", "swap", "aborted"}, \
        "состав кодов восстановления не тот (код занятости парой вернулся?)"


def test_codes_of_former_copies_are_gone():
    """Копии 4.x не разбираются: кодов случайного ключа, копии шлюза, реплики прежней формы нет."""
    for name in ("GUEST", "MAIL", "RANDOM_KEY", "GW_COPY", "STEP_FAILED", "PEER_FORMER", "SCHEMA_OLDER",
                 "NOT_RELEASE", "GITHUB_DOWN", "NO_RELEASE", "OTHER_DIGEST", "META_BAD", "OTHER_GENERATION",
                 "UP_REQUIRES", "FETCH_FAILED"):
        assert not hasattr(m, name), f"код {name} прежних копий или перехода на выпуск вернулся"
    for name in ("CopyFact", "CopyFactKind", "MarkAt", "WaitFact", "WaitKind", "Prepared", "RestoreDone",
                 "MergeMark", "PerTable", "ReleaseKind", "ReleaseStep"):
        assert not hasattr(m, name), f"снятый тип {name} вернулся в договор"
    assert not hasattr(_accept, "GW_ROLE"), "правило приёма снова узнаёт копию шлюза"
    assert get_args(_crypto.Mode) == ("passphrase", "other"), "режим файла копии снова узнаёт прежний вид"


def test_the_inspection_codes_are_named():
    assert (m.OPEN, m.NOT_BACKUP, m.WRONG_PHRASE, m.TOO_OLD, m.NEWER, m.COPY_GENERATION, m.OTHER_ADMIN,
            m.BUILD_COPY, m.SCHEMA_NEWER, m.DB_UNREADABLE) == (
        "open", "not_backup", "wrong_phrase", "too_old", "newer", "copy_generation", "other_admin", "build_copy",
        "schema_newer", "db_unreadable")
    assert (m.NO_PHRASE, m.SHORT, m.NO_FILE, m.RUNNING, m.HOST, m.LAUNCH) == (
        "no_phrase", "short", "no_file", "running", "host", "launch")


def test_the_plan_names_the_release_of_the_copy_and_the_report_has_no_switch():
    assert "version" in m.RestorePlan.__dataclass_fields__
    assert "release" not in m.RestorePlan.__dataclass_fields__
    assert "version" not in m.RestoreReport.__dataclass_fields__
    assert [f.name for f in dataclasses.fields(m.RestoreFailed)] == ["code", "detail"]
    assert "blocked" in m.RestoreMerge.__dataclass_fields__


def test_made_carries_the_mail_outcome():
    assert [f.name for f in dataclasses.fields(m.Made)] == ["names", "partial", "made_at", "caption", "mailed_to",
                                                            "mail_failed", "mail_check"]
    made = m.Made(names=[], partial=False, made_at="2026-01-15T12:00:00+03:00",  # type: ignore[arg-type]
                  caption=m.Caption([], [], []))
    assert (made.mailed_to, made.mail_failed, made.mail_check) == (None, False, "")


def test_slot_rows_and_busy_carry_numbers_not_names():
    assert [f.name for f in dataclasses.fields(m.SlotRow)] == ["slot", "state", "keep_at"]
    assert [f.name for f in dataclasses.fields(m.Busy)] == ["kind", "slot"]
    assert set(get_args(m.BusyKind)) == {"join", "rekey"}
    assert set(get_args(m.SlotState)) == {"outdated", "waiting", "offline"}


def test_the_fingerprint_is_twelve_characters():
    from awgbot.proto.types import SHAPES
    assert SHAPES[m.Fingerprint]("0123456789ab") and not SHAPES[m.Fingerprint]("0123456789abc"), \
        "отпечаток присланной копии — не 12 знаков"


# ── настройки ────────────────────────────────────────────────────────────────

def test_the_settings_keep_their_defaults():
    """Умолчания — нынешние: копии включены, канал — чат, 1-е число, 12 часов."""
    got = {s.key: s.default for s in m.SETTINGS}
    assert got == {"app.scheduler.backup_enabled": True, "app.scheduler.backup_channel": "telegram",
                   "app.scheduler.backup_day": 1, "app.scheduler.backup_hour": 12}
    assert all(s.file == "agent/schedule.yaml" for s in m.SETTINGS)


def test_the_day_and_hour_have_their_bounds():
    assert (m.DAY.limits.lo, m.DAY.limits.hi) == (1, 28), "день месячной копии вне 1…28 — расписание отвергнет"
    assert (m.HOUR.limits.lo, m.HOUR.limits.hi) == (0, 23)
    assert set(m.CHANNEL.limits.choices) == {"telegram", "email"}


# ── каталог событий ──────────────────────────────────────────────────────────

OWN_EVENTS = {"evt_backup_done", "evt_backup_partial", "evt_backup_missed", "evt_backup_refused",
              "evt_backup_restore_done", "evt_backup_restore_failed", "evt_backup_gateway_back",
              "evt_backup_gateway_not_back", "evt_backup_copy_relayed"}


def test_the_relayed_copy_asks_by_its_thread_with_restore_and_drop():
    """Копия, присланная через шлюз, — вопрос администратору сервера: восстановить или убрать; ждёт один."""
    raw = _raw()["evt_backup_copy_relayed"]
    assert raw["owner"] == "agent.backups" and raw["thread"] == "backup_copy_relayed" and "dedup" not in raw
    assert raw["actions"] == ["do:restore", "do:restore_drop"]
    assert shipped().fields("evt_backup_copy_relayed") == {"slot": "slot", "fp": "str"}


def test_the_module_owns_exactly_its_nine_events():
    from awgbot.agent.backups import events as own
    assert {k for k in own.EMITS} == OWN_EVENTS, "перечень выпуска модуля не совпадает с каталогом"
    cat = shipped()
    own = {n for n in cat.names() if cat.owner(n) == "agent.backups"}
    assert own == OWN_EVENTS
    for n in ("evt_backup_gateway_settings_not_returned", "evt_backup_gateway_settings_returned"):
        assert cat.owner(n) == "agent.gw.keep", f"{n}: выпускает сторона шлюза, не копии сервера"


def test_copy_events_carry_names_and_mailed():
    cat = shipped()
    for n in ("evt_backup_done", "evt_backup_partial"):
        f = cat.fields(n)
        assert f["names"] == "list<str>" and f["mailed"] == "bool" and f["at"] == "moment"
        assert f["offline_seen"] == "list<moment>" and f["offline_keep"] == "list<moment>"


def test_refusal_and_failed_restore_are_reason_codes_with_os_text():
    cat = shipped()
    for n in ("evt_backup_refused", "evt_backup_restore_failed"):
        assert cat.fields(n) == {"reason": "reason_code", "os": "os_text?"}, f"{n}: причина не кодом"
    assert cat.variants("evt_backup_restore_failed") in ((), ("",)), "у отказа восстановления — один вариант"
    assert "version" not in cat.fields("evt_backup_restore_done"), "итог восстановления несёт переход на выпуск"
    assert cat.fields("evt_backup_restore_done")["lost_addresses"] == "list<address>"


def _raw() -> dict:
    return tomllib.loads(Path(proto_pkg.__file__).with_name("events.toml").read_text())


def test_after_delivery_actions_are_named_in_the_catalog():
    raw = _raw()
    for n in ("evt_backup_done", "evt_backup_partial"):
        assert raw[n]["after_ack"] == "backups.delivered" and raw[n]["after_fail"] == "backups.refused"
    assert raw["evt_backup_missed"]["after_ack"] == "backups.missed_told"
    assert raw["evt_backup_missed"]["dedup"] == "{month}", "пропуск без фразы — не раз на месяц"


# ── реестр владения ──────────────────────────────────────────────────────────

def _owners() -> dict:
    return tomllib.loads(Path(proto_pkg.__file__).with_name("owners.toml").read_text())


def test_the_phrase_is_a_secret_and_kept_on_restore():
    st = _owners()["state"]["st_backups"]
    assert st["owner"] == "agent.backups"
    assert set(st["secret"]) == {"backup_passphrase"}
    assert st["backup"]["backup_passphrase"] == "phrase", \
        "восстановление перетирает заданную сейчас фразу"
    assert st["backup"]["backup_prints"] == "out", "отпечатки живого сервера уходят в копию"
    assert st["backup"]["backup_waiting"] == "out", "запись ждущих копий приезжает из копии к пустой очереди"
    assert set(st["keys"]) == {"restore_wait", "backup_event_due", "backup_waiting", "backup_passphrase",
                               "last_backup", "backup_nokey_noticed", "backup_prints", "restore_provision",
                               "restore_told"}, \
        "ключи состояния копий не те (отметка слитого эпизода вернулась?)"


def test_the_catalog_and_the_markers_are_the_modules_files():
    files = _owners()["file"]
    assert files["/var/lib/awg-bot/backups/*"]["owner"] == "agent.backups"
    assert set(files["/var/lib/awg-bot/backups/*"]["reads"]) == {"installer", "core.update"}
    for marker in ("restore-done.json", "restore-failed.json", "restore-ui.json"):
        rec = files[f"/var/lib/awg-bot/{marker}"]
        assert rec["owner"] == "agent.backups" and rec["writes"] == ["installer"]
