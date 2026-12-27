"""Итог оборванной второй половины обновления — меткой для агента, а не сообщением.

Ловушка второй половины (post_update_rescue) поднимает службу на том, что есть, и
оставляет в каталоге данных `update-aborted` — JSON `{"variant": …}`: partial —
прежняя версия не возвращена, reverted — возвращены код и окружение,
reverted_with_data — и данные на момент обновления. Метку на старте читает и
снимает агент (`Marks.aborted_take`), слова строит показывающий. Поэтому метка
лежит раньше запуска службы, а отказ её записи запуск не отменяет.

Здесь же — архив выпуска и подпись для набора шлюза (`release_keep`): пару
передаёт первая половина (AWG_UPDATE_TGZ, AWG_UPDATE_SIG), без неё архива нет.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from awgbot.agent.updates._host.marks import ABORTED, Marks
from awgbot.agent.updates._self.apply import ABORTED_VARIANTS
from awgbot.render.updates import LOST
from tests5.kit.shell import flat, parts_life
from tests5.scripts.update.test_cli_script import _extract_func, return_part

pytestmark = pytest.mark.unit


def _rescue(tmp_path: Path, outcome: str, *, data_file: bool = False) -> tuple[subprocess.CompletedProcess, Path, list[str]]:
    """Настоящие post_update_rescue и update_aborted_mark; исход задают подставные
    шаги возврата: partial — прежнего кода нет, reverted — код вернулся,
    reverted_with_data — вернулись и данные снимка. `data_file` — на месте каталога
    данных файл: запись метки отказывает и под root (права каталога root не держат)."""
    data = tmp_path / "data"; data.mkdir()
    log = tmp_path / "calls"
    prev = tmp_path / "prev"
    if outcome != "partial":
        prev.mkdir()
    snap = tmp_path / "snap"; snap.mkdir()
    if outcome == "reverted_with_data":
        (snap / "meta").write_text("PREV=5.0.0\n", encoding="utf-8")
    script = flat()
    prog = "\n".join([
        f'DATA_DIR="{data}"; UPDATE_ABORTED="{data}/{ABORTED}"; UPDATE_POST=/nonexistent',
        "UPDATE_RUNNING=/nonexistent", parts_life(script), return_part(script, tmp_path),
        f'AWG_UPDATE_PREV="{prev}"; PREV_DATA="{snap}"; PREV_DATA_NEW=1',
        'warn() { echo "WARN $*" >&2; }',
        # журнал службы — с тем, лежит ли метка в момент вызова
        f'systemctl() {{ echo "systemctl $* mark=$([ -f "$UPDATE_ABORTED" ] && echo yes || echo no)" >> "{log}"; }}',
        "core_stop() { :; }; venv_rollback() { :; }; prev_data_unstage() { :; }",
        "update_guard_disarm() { :; }; update_work_drop() { :; }",
        # раскладка легла (PD_STAGED — как у настоящей), прежний код цел и встал на место
        "prev_data_stage() { PD_STAGED=1; }; prev_data_put() { :; }; prev_data_stage_refused() { echo DUMMY; }",
        "restore_prev_code() { :; }; prev_code_whole() { :; }",
        _extract_func(script, "post_update_rescue"), _extract_func(script, "update_aborted_mark"),
        _extract_func(script, "agent_mark_put"),
        # ловушкой выхода, как во второй половине: код прогона остаётся кодом отказа
        (f'rmdir "{data}"; printf DUMMY > "{data}"; ' if data_file else "") + "trap post_update_rescue EXIT; exit 1",
    ])
    r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30,
                       env={"PATH": "/usr/bin:/bin"})
    calls = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
    return r, data, calls


@pytest.mark.parametrize("outcome", ["partial", "reverted", "reverted_with_data"])
def test_each_outcome_leaves_a_mark_the_agent_takes(tmp_path, outcome):
    r, data, calls = _rescue(tmp_path, outcome)
    assert r.returncode == 1, r.stdout + r.stderr
    got = Marks(data).aborted_take()
    assert got == {"variant": outcome} and got["variant"] in ABORTED_VARIANTS, got
    assert (LOST[1:] in r.stderr) is (outcome != "partial"), "о возможной потере — только когда прежняя версия вернулась"
    assert not (data / ABORTED).exists(), "метка не снята агентом"
    assert [p.name for p in data.iterdir()] == [], "рядом с меткой остался временный файл"


def test_the_mark_lies_before_the_service_starts(tmp_path):
    _r, _data, calls = _rescue(tmp_path, "reverted")
    starts = [c for c in calls if c.startswith("systemctl start ")]
    assert starts == ["systemctl start awg-agent mark=yes", "systemctl start awg-bot mark=yes"], calls


def test_a_mark_that_does_not_land_does_not_cancel_the_start(tmp_path):
    r, data, calls = _rescue(tmp_path, "partial", data_file=True)
    assert "WARN метка итога обновления не записана" in r.stderr, r.stderr
    assert [c for c in calls if c.startswith("systemctl start awg-agent")], calls
    assert data.is_file() and not (data / ABORTED).exists()


def test_the_rescue_sends_nothing_itself():
    body = _extract_func(flat(), "post_update_rescue")
    assert "python" not in body, "ловушка шлёт сообщение сама"


# ── архив выпуска для набора шлюза ───────────────────────────────────────────

def _release_keep(tmp_path: Path, env: dict[str, str]) -> tuple[subprocess.CompletedProcess, Path]:
    root = tmp_path / "opt"; (root / "awgbot").mkdir(parents=True)
    (root / "awgbot" / "__version__.py").write_text('__version__ = "5.0.1"\n', encoding="utf-8")
    src = flat()
    prog = "\n".join([
        "set -euo pipefail",
        f'INSTALL_DIR="{root}"; RELEASE_DIR="$INSTALL_DIR/.release"',
        'log() { echo "LOG $*"; }; warn() { echo "WARN $*" >&2; }; is_gateway_role() { return 1; }',
        _extract_func(src, "tree_version"), _extract_func(src, "release_keep"), _extract_func(src, "release_drop"),
        "release_keep",
    ])
    r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30,
                       env={"PATH": "/usr/bin:/bin", **env})
    return r, root / ".release"


def _pair(folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    tgz = folder / "awg-bot.tgz"; tgz.write_bytes(b"DUMMY archive")
    (folder / "awg-bot.tgz.sig").write_bytes(b"DUMMY signature")
    return tgz


def test_the_accepted_pair_is_kept_for_the_gateway_kit(tmp_path):
    tgz = _pair(tmp_path / "dl")
    r, rel = _release_keep(tmp_path, {"AWG_UPDATE_TGZ": str(tgz), "AWG_UPDATE_SIG": "1"})
    assert r.returncode == 0 and "архив выпуска с подписью сохранён для набора шлюза" in r.stdout, r.stdout + r.stderr
    assert {p.name: p.read_bytes() for p in rel.iterdir()} == {
        "awg-bot.tgz": b"DUMMY archive", "awg-bot.tgz.sig": b"DUMMY signature", "version": b"5.0.1\n"}


def test_a_signature_not_accepted_by_the_first_half_is_not_kept(tmp_path):
    tgz = _pair(tmp_path / "dl")
    r, rel = _release_keep(tmp_path, {"AWG_UPDATE_TGZ": str(tgz), "AWG_UPDATE_SIG": "0"})
    assert r.returncode == 0 and "без подписи" in r.stdout, r.stdout + r.stderr
    assert sorted(p.name for p in rel.iterdir()) == ["awg-bot.tgz", "version"]


def test_without_the_archive_of_the_first_half_nothing_is_kept_even_with_a_cleanup_path(tmp_path):
    """Пути архива первая половина не передала: архива нет — пара прежней версии
    прочь; путь уборки (AWG_UPDATE_CLEANUP) архивом не считается."""
    folder = tmp_path / "dl"; tgz = _pair(folder)
    (tmp_path / "opt" / ".release").mkdir(parents=True)
    (tmp_path / "opt" / ".release" / "version").write_text("5.0.0\n", encoding="utf-8")
    r, rel = _release_keep(tmp_path, {"AWG_UPDATE_CLEANUP": str(tgz)})
    assert r.returncode == 0, r.stdout + r.stderr
    assert not rel.exists() and tgz.exists()
