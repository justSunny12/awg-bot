"""Общие типы договора службы хоста (`awgbot/core/model.py`): исход исполнения `Ran[H]`, его
инварианты и коды, перечни причин отказов.

Цена ошибки: исход `ok` без `how` или `refused` без `why` агент не может разобрать — решение
модуля агента принимается «по умолчанию», то есть наугад; предупреждение у отказа выглядит
как «сделано, но не всё»; код вне перечня у агента не называется словами вовсе. Перечни
отказов — общий язык службы хоста, ядра агента и бота: снятый или переименованный код
(`install_busy` вместо `installing`, `downgrade` вместо `older`) расходится между частями.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Literal, get_args

import pytest

from awgbot.core import model as M
from awgbot.proto import codec
from awgbot.proto.errors import ApiError
from awgbot.proto.types import SYS_TEXT_MAX

REPO = Path(__file__).resolve().parents[3]
CONTRACT_FILES = sorted([*(REPO / "awgbot/core").glob("*/api.py"), *(REPO / "awgbot/core").glob("*/model.py"),
                         REPO / "awgbot/core/model.py"])
H = M.Ran[Literal["done", "same"]]


# ── инварианты исхода ────────────────────────────────────────────────────────
@pytest.mark.parametrize("ran, problem", [
    (M.Ran("ok", "done"), None),
    (M.Ran("ok", "done", warns=("dkms_remove",)), None),
    (M.Ran("refused", why="usage"), None),
    (M.Ran("timeout"), None),
    (M.Ran("ok"), "ran_ok"),
    (M.Ran("ok", "done", why="usage"), "ran_ok"),
    (M.Ran("refused"), "ran_refused"),
    (M.Ran("refused", "done", why="usage"), "ran_refused"),
    (M.Ran("refused", why="usage", warns=("dkms_remove",)), "ran_warns"),
    (M.Ran("timeout", "done"), "ran_timeout"),
    (M.Ran("timeout", why="usage"), "ran_timeout"),
    (M.Ran("timeout", warns=("dkms_remove",)), "ran_warns"),
])
def test_each_end_carries_exactly_its_fields(ran, problem):
    """`ok` — назван `how`, нет `why`; `refused` — назван `why`, нет `how`; `timeout` — ни того,
    ни другого; предупреждения — только при `ok`."""
    assert ran.wire_problem() == problem, ran


def test_the_outcome_is_frozen():
    ran = M.Ran("ok", "done")
    with pytest.raises(AttributeError):
        ran.end = "refused"                      # type: ignore[misc]


def test_the_wire_takes_only_the_variants_of_the_operation():
    """`how` — вариант из перечня операции (`H`), а не любая строка."""
    assert codec.decode(H, codec.encode(H, M.Ran("ok", "same"))) == M.Ran("ok", "same")
    with pytest.raises(ApiError) as e:
        codec.encode(H, M.Ran("ok", "created"))
    assert e.value.data["why"] == "not_listed", e.value


@pytest.mark.parametrize("field, value", [("why", "no_such_code"), ("end", "partly")])
def test_the_wire_takes_only_codes_of_the_lists(field, value):
    wire = codec.encode(H, M.Ran("refused", why="usage"))
    wire[field] = value
    with pytest.raises(ApiError):
        codec.decode(H, wire)


def test_warnings_are_capped_and_the_text_is_system_text():
    with pytest.raises(ApiError):
        codec.encode(H, M.Ran("ok", "done", warns=("dkms_remove",) * (M.WARNS + 1)))
    codec.encode(H, M.Ran("ok", "done", warns=("dkms_remove",) * M.WARNS))
    with pytest.raises(ApiError):
        codec.encode(H, M.Ran("ok", "done", text="x" * (SYS_TEXT_MAX + 1)))


# ── перечни ──────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("name", ["End", "Why", "Warn", "BusyWhy", "UnavailableWhy", "FailedWhy", "InvalidWhy",
                                  "DeniedWhy", "LimitWhy", "TimeoutWhy"])
def test_every_list_has_no_repeated_code_and_codes_are_words(name):
    codes = get_args(getattr(M, name))
    assert len(codes) == len(set(codes)), [c for c in codes if codes.count(c) > 1]
    assert all(re.fullmatch(r"[a-z][a-z0-9_]*", c) for c in codes), codes


def test_reasons_of_the_executor_include_the_named_codes_of_the_base():
    """Коды, которые называет договор общей части и модулей этой порции: строка без кода —
    `unknown`; шаги самой службы хоста — `spawn`; смена порта sshd — `sshd_*`; уборка модуля
    ядра — `no_manifest`, `awg_*`; предупреждение `dkms_remove`."""
    why = set(get_args(M.Why))
    assert {"unknown", "spawn", "tool_missing", "unit_restore", "input_write"} <= why
    assert {"sshd_read", "sshd_listen", "sshd_write", "sshd_check", "sshd_effective", "sshd_restart", "sshd_silent",
            "sshd_slow", "sshd_program"} <= why
    assert {"no_manifest", "awg_untagged", "awg_tag_mismatch", "awg_old_loaded"} <= why
    assert "dkms_remove" in get_args(M.Warn)


def test_a_reading_program_has_three_named_failures_and_a_missing_one_is_unavailable():
    """«Не узнать» называется кодом: `spawn` (не запустилась), `timeout` (не ответила в срок),
    `exit` (отказала ненулевым кодом — новый код); программы нет — `unavailable{program}`."""
    assert {"spawn", "timeout", "exit", "read", "write"} <= set(get_args(M.FailedWhy))
    assert {"program", "scripts"} <= set(get_args(M.UnavailableWhy))


def test_the_installation_lock_is_busy_update_and_the_downgrade_older():
    """Занятость установки — `busy{why: update}` (у восстановления тоже), отказ понижения —
    `older`; прежних слов в договоре нет ни в одном файле."""
    denied = set(get_args(M.DeniedWhy))
    assert "older" in denied and "update" in get_args(M.BusyWhy)
    assert not {"class", "actor", "part", "hello"} & denied, "слова провода — в proto/errors.WIRE_WHY"
    assert not {"install_busy", "downgrade", "installing"} & denied
    for path in CONTRACT_FILES:
        text = path.read_text(encoding="utf-8")
        assert "install_busy" not in text and "downgrade" not in text, path


def test_the_busy_reasons_name_job_and_update():
    """`busy{why: update}` — идёт другая установка (повтор имеет смысл), `busy{why: job}` —
    задание того же вида либо, у установки, восстановления и отката, любого; оба — занятость,
    не запрет."""
    assert {"job", "update", "lock"} <= set(get_args(M.BusyWhy))


def test_the_limit_reasons_name_their_ceilings_and_stale_has_no_list():
    assert {"confs", "file", "opt_value", "sets"} <= set(get_args(M.LimitWhy))
    assert not hasattr(M, "StaleWhy")


def test_there_is_no_third_kind_of_answer_in_the_contract_files():
    """Снятые формы ответа исполнителя (`Script`, `PairScript`, `KvLine`, `Output`) и голый
    `how: str` в договорах модулей не появляются."""
    for path in CONTRACT_FILES:
        text = path.read_text(encoding="utf-8")
        for word in ("class Script", "PairScript", "KvLine", "class Output", "how: str"):
            assert word not in text, f"{path}: {word}"
