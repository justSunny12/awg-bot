"""`host.awg_prune` — уборка прежних сборок модуля ядра скриптом поставки (исход `Ran`), и
поколение AmneziaWG хоста — `host.awg_gen`, `host.awg_gen_put` (файл состояния хоста, его
пишут установщик и финал переезда).

Цена ошибки: отказ скрипта, принятый за успех, — агент считает прежние сборки убранными, а
диск остаётся забит; код причины, потерянный при разборе, — у бота нет слов «сначала
перезагрузка»; поколение, прочитанное «первым» при нечитаемом файле, — переезд профилей
повторяется поверх идущего; запись поколения, стёршая строки установщика, — установщик
теряет тег собранного модуля и пересобирает его заново.
"""
from __future__ import annotations

import pytest

from awgbot.proto.types import SYS_TEXT_MAX
from awgbot.core.host.facts import PRUNE_S

from tests5.kit.core import contract, outcome
from tests5.kit.core.system import alive

KERNEL = "awg-kernel-install.sh"
STATE = "/etc/awg-bot/awg.state"


def _script(system, out="", err="", code=0, **kw):
    system.script(KERNEL)
    system.program(KERNEL, out=out, err=err, code=code, install=False, **kw)


# ── awg_prune ────────────────────────────────────────────────────────────────
def test_prune_runs_the_delivery_script_and_answers_a_variant_of_its_list(core_system, core_as):
    _script(core_system, out="prune: pruned\n")
    ran = core_as("agent").call("host.awg_prune")
    outcome.assert_ran(ran, "ok")
    assert ran.how in ("pruned", "nothing"), ran
    assert len(core_system.calls(KERNEL)) == 1


@pytest.mark.parametrize("word", ["pruned", "nothing"])
def test_the_variant_is_the_word_of_the_summary_line_and_the_manifest_lies_next_to_the_script(core_system, core_as,
                                                                                              word):
    _script(core_system, out=f"убираю прежние сборки\nprune: {word}\n")
    outcome.assert_ran(core_as("agent").call("host.awg_prune"), "ok", how=word)
    [call] = core_system.calls(KERNEL)
    assert call.args == ("prune",) and call.env.get("AWG_LOCK") == "/opt/awg-bot/install/awg.lock", call


def test_a_successful_run_without_its_summary_line_is_unknown_not_a_guessed_variant(core_system, core_as):
    _script(core_system, out="готово\n")
    outcome.assert_ran(core_as("agent").call("host.awg_prune"), "refused", why="unknown")


def test_a_script_that_outlives_its_term_is_a_timeout_outcome_and_is_killed(core_system, core_as, core_scaled):
    """Скрипт снят по сроку — исход `timeout` (что успел, осталось), а не отказ вызова; сам скрипт
    и после SIGTERM, который он не слушает, — добит."""
    core_scaled(PRUNE_S)
    _script(core_system, out="prune: pruned\n", hang=True, ignore_term=True)
    outcome.assert_ran(core_as("agent").call("host.awg_prune"), "timeout")
    [call] = core_system.calls(KERNEL)
    assert not alive(call.pid), "скрипт, не уложившийся в срок, остался жить"


@pytest.mark.parametrize("why", ["no_manifest", "awg_untagged", "awg_tag_mismatch", "awg_old_loaded"])
def test_a_refusal_of_the_script_is_an_outcome_with_the_code_its_line_names(core_system, core_as, why):
    """Код — из скобок строки причины; слова после кода — в тексте, решений по нему нет."""
    _script(core_system, err=f"[awg:ОШИБКА[{why}]] слова для человека у терминала\n", code=1)
    ran = core_as("agent").call("host.awg_prune")
    outcome.assert_ran(ran, "refused", why=why)
    assert "слова для человека" in ran.text, ran


@pytest.mark.parametrize("line", ["ОШИБКА: строка без кода\n", "ОШИБКА[no_such_code]: код вне перечня\n",
                                  "просто вывод\n"])
def test_a_refusal_without_a_listed_code_is_unknown(core_system, core_as, line):
    _script(core_system, err=line, code=1)
    outcome.assert_ran(core_as("agent").call("host.awg_prune"), "refused", why="unknown")


def test_a_warning_line_of_a_successful_run_is_its_warning(core_system, core_as):
    _script(core_system, out="[awg:![dkms_remove]] dkms remove не прошёл\nprune: pruned\n")
    ran = core_as("agent").call("host.awg_prune")
    outcome.assert_ran(ran, "ok", warns=("dkms_remove",))


def test_keys_in_the_output_do_not_reach_the_text_and_the_text_is_capped(core_system, core_as):
    """Хвост вывода вычищен от ключей и обрезан службой хоста."""
    noise = "строка вывода\n" * 400
    _script(core_system, err=f"PrivateKey = {contract.KEY}\n{noise}ОШИБКА[no_manifest]: нет манифеста\n", code=1)
    ran = core_as("agent").call("host.awg_prune")
    outcome.assert_ran(ran, "refused", why="no_manifest")
    assert contract.KEY not in ran.text and len(ran.text) <= SYS_TEXT_MAX, ran.text[-200:]


def test_without_the_scripts_directory_prune_is_unavailable(core_system, core_as):
    core_system.remove("/opt/awg-bot/install")
    outcome.assert_refusal(core_as("agent").refused("host.awg_prune"), "unavailable", "scripts")
    assert KERNEL not in core_system.programs_run()


def test_a_script_that_cannot_start_touches_nothing_and_is_a_refusal(core_system, core_as):
    """Исполнитель не запустился — ничего не тронуто: отказ операции, а не исход."""
    core_system.script(KERNEL, executable=False)
    err = core_as("agent").refused("host.awg_prune")
    outcome.assert_refusal(err, "failed", "spawn")


# ── awg_gen ──────────────────────────────────────────────────────────────────
def test_without_the_state_file_the_host_is_first_generation_without_a_move(core_system, core_as):
    core_system.remove(STATE)
    got = core_as("agent").call("host.awg_gen")
    assert (got.applied, got.target, got.module_built) == (1, None, ""), got


def test_the_generation_is_read_from_the_lines_of_the_state_file(core_system, core_as):
    core_system.file(STATE, "AWG_GENERATION_APPLIED=2\nAWG_GENERATION_TARGET=3\nAWG_MODULE_TAG_BUILT=v1.0.2\n")
    got = core_as("agent").call("host.awg_gen")
    assert (got.applied, got.target, got.module_built) == (2, 3, "v1.0.2"), got


def test_a_state_file_that_is_there_and_does_not_read_is_failed_read(core_system, core_as):
    """Отказ чтения файла хоста называет файл (`data.path`) — правило перечня `FailedWhy`."""
    core_system.unreadable(STATE)
    err = core_as("agent").refused("host.awg_gen")
    outcome.assert_refusal(err, "failed", "read")
    assert core_system.logical(str(err.data.get("path"))) == STATE, err


def test_writing_the_generation_keeps_the_lines_of_the_installer(core_system, core_as):
    core_system.file(STATE, "AWG_MODULE_TAG_BUILT=v1.0.2\nAWG_TOOLS_TAG_BUILT=v1.0.1\nAWG_GENERATION_APPLIED=1\n")
    agent = core_as("agent")
    assert agent.call("host.awg_gen_put", applied=2, target=None) is True
    text = core_system.read(STATE).decode()
    assert "AWG_MODULE_TAG_BUILT=v1.0.2" in text and "AWG_TOOLS_TAG_BUILT=v1.0.1" in text, text
    got = agent.call("host.awg_gen")
    assert (got.applied, got.target, got.module_built) == (2, None, "v1.0.2"), got


def test_the_same_generation_again_does_not_touch_the_file(core_system, core_as):
    agent = core_as("agent")
    agent.call("host.awg_gen_put", applied=2, target=3)
    before = core_system.read(STATE)
    mtime = core_system.path(STATE).stat().st_mtime_ns
    assert agent.call("host.awg_gen_put", applied=2, target=3) is False
    assert core_system.read(STATE) == before and core_system.path(STATE).stat().st_mtime_ns == mtime


def test_a_generation_that_cannot_be_written_is_failed_write(core_system, core_as):
    core_system.remove("/etc/awg-bot")
    core_system.file("/etc/awg-bot", "not a directory\n")
    err = core_as("agent").refused("host.awg_gen_put", applied=2, target=None)
    outcome.assert_refusal(err, "failed", "write")
    assert core_system.logical(str(err.data.get("path"))) == STATE, err
