"""`update` по договору без исполнения: состав, вид и класс времени, классы клиентов, пределы
типов и коды отказов в перечне общего договора.

Цена ошибки: операция установки, открытая терминалу, — на хост от root
ставится выпуск мимо агента и его сверок (линия, «не старше»);
`update.state`, закрытое терминалу, — команды `awg-bot` при остановленном агенте не узнают о
идущей установке и начинают второе дело поверх неё; код понижения вне перечня — бот не
называет причину, а агент принимает отказ за сбой связи и повторяет.
"""
from __future__ import annotations

import os
from typing import get_args

import pytest

from awgbot.core import model as core_model
from awgbot.core import verify
from awgbot.core.update import model as um

from tests5.kit.core import contract, outcome

OPS = sorted(contract.ops("update"))
TABLE = {                         # вид, класс времени, ответ-секрет
    "apply": ("act", "apply", False), "state": ("read", "read", False), "alive": ("act", "apply", False),
    "commit": ("act", "apply", False), "revert": ("act", "apply", False),
    "revert_ready": ("read", "apply", False), "prev_sweep": ("act", "apply", False),
    "restore": ("act", "apply", False),
}
CLIENTS = {name: ({"agent", "cli"} if name == "state" else {"agent"}) for name in TABLE}


def test_the_module_has_exactly_the_operations_of_the_table():
    """Восемь операций: установка, занятость, три служебные команды набора, проверка отката,
    уборка снимка данных и запуск восстановления."""
    assert set(OPS) == set(TABLE), sorted(set(OPS) ^ set(TABLE))


@pytest.mark.parametrize("name", OPS)
def test_kind_time_class_and_secret_are_those_of_the_table(name):
    op = f"update.{name}"
    assert (contract.kind(op), contract.time_class(op), contract.secret(op)) == TABLE[name], op


@pytest.mark.parametrize("name", OPS)
def test_every_operation_is_the_agents_and_the_busy_state_is_the_terminals_too(name):
    """Терминал сверяется с занятостью установки до вызова агента; ставить, фиксировать,
    откатывать и восстанавливать он через службу хоста не может."""
    assert contract.clients(f"update.{name}") == CLIENTS[name], name


@pytest.mark.parametrize("op, cls", [(f"update.{n}", c) for n in OPS for c in contract.closed_to(f"update.{n}")])
def test_a_closed_class_is_denied_and_nothing_runs_or_lands(core_system, core_as, op, cls):
    opened: list[int] = []

    def fd():
        opened.append(contract.scratch_fd())
        return opened[-1]
    try:
        caller = core_as(cls)
        caller.hello()
        before = core_system.tree("/")
        err = caller.refused(op, **contract.sample_args(op, fd=fd))
    finally:
        for f in opened:
            os.close(f)
    outcome.assert_refusal(err, "denied", "class")
    assert core_system.calls() == [], f"{op} от {cls} запустил программу"
    assert core_system.tree("/") == before, f"{op} от {cls} тронул файлы хоста"


@pytest.mark.parametrize("cls", ["agent", "cli"])
def test_the_busy_state_reaches_the_executor_for_the_agent_and_the_terminal(core_as, cls):
    """Класс открыт — ответ исполнителя (или его отказ), но не `denied{class}`."""
    try:
        got = core_as(cls).call("update.state")
    except Exception as e:                          # noqa: BLE001 — модуль без тела отвечает сбоем
        assert getattr(e, "name", None) is not None, f"не отказ провода, а сбой стенда: {e!r}"
        assert (getattr(e, "name", None), getattr(e, "data", {}).get("why")) != ("denied", "class"), e
        assert getattr(e, "name", None) != "unknown_op", e
    else:
        outcome.check_answer("update.state", got)


def test_the_limits_are_those_of_the_contract():
    """Архив — до 256 МиБ, подпись — тот же предел, что у команды проверки установщика, шаг
    набора — столько, сколько читает установщик."""
    assert (um.ARCHIVE_MAX, um.SIG_MAX, um.HOLD, um.PATH_MAX) == (256 << 20, 1024, 16, 256)
    assert um.SIG_MAX == verify.SIG_MAX, "служба хоста и установщик меряют подпись разными пределами"


def test_every_check_code_of_the_signature_is_a_denial_reason_of_the_contract():
    """Каждый код проверки подписи `core/verify.py` — причина `denied` договора: бот называет
    её своими словами, а не «неизвестная ошибка»."""
    denied = set(get_args(core_model.DeniedWhy))
    assert set(verify.WORDS) <= denied, sorted(set(verify.WORDS) - denied)
    assert {"no_sig", "older", "copy"} <= denied


def test_the_install_busy_code_is_one_word_on_both_levels():
    """Занятость установки: отказ операции `busy{update}` — и у восстановления (прежних `installing`,
    `install_busy` и `downgrade` нет)."""
    assert "update" in get_args(core_model.BusyWhy)
    for gone in ("install_busy", "installing", "downgrade", "release", "version"):
        assert gone not in get_args(core_model.DeniedWhy), gone

