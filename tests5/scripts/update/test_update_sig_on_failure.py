"""awg-bot.sh: подпись рядом с архивом самообновления убирается на каждом пути
отказа установщика; архив — как прежде (остаётся).

Служба хоста кладёт архив выпуска и его подпись в /tmp и запускает установщик
(`AWG_UPDATE_CLEANUP` — путь архива). Конец удачной второй половины убирает оба;
отказ — первой половины до остановки службы, её ловушки после остановки и второй
половины — прежде не убирал ничего. Подпись — новое рядом с архивом, её судьба
теперь — уборка на любом отказе; судьба самого архива не меняется.

Отказ первой половины до остановки службы у установщика, взявшего замок, ещё и
оставляет агенту отметку `update-first-failed` (её снимает следующий установщик).

Пути /tmp — настоящие (правило уборки — только из /tmp), каталог теста убирается.
"""
from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

from tests5.kit.shell import flat
from tests5.scripts.update import test_update_signature as sig
from tests5.scripts.update.test_cli_script import _extract_func
from tests5.scripts.update.test_update_prev_data import _Cross

pytestmark = pytest.mark.unit


@pytest.fixture
def drop():
    """Архив и подпись службы хоста — в /tmp, как их кладёт она."""
    base = Path(tempfile.mkdtemp(dir="/tmp", prefix="awgt-sig-"))
    tgz = base / "awg-bot-update-0011223344556677.tgz"
    tgz.write_bytes(b"DUMMY not an archive")
    Path(f"{tgz}.sig").write_bytes(b"DUMMY signature")
    try:
        yield tgz
    finally:
        shutil.rmtree(base, ignore_errors=True)


def _left(tgz: Path) -> tuple[bool, bool]:
    return tgz.exists(), Path(f"{tgz}.sig").exists()


def test_a_first_half_refused_before_the_stop_drops_the_signature_only(tmp_path, drop):
    stage = sig.Stage(tmp_path, keys=False)
    stage.tgz = drop                                       # подпись не проверить (ключей нет) — отказ до остановки
    r = stage.run(env={"AWG_UPDATE_CLEANUP": str(drop)})
    assert r.returncode == 1 and "DIE подпись выпуска не принята" in r.stderr, r.stdout + r.stderr
    assert stage.stopped() == []
    assert _left(drop) == (True, False)


def test_the_trap_after_the_stop_drops_the_signature_only(tmp_path, drop):
    script = flat()
    prog = "\n".join([
        'SERVICE=awg-bot; UPDATE_PREV=""; UPDATE_TMP=""',
        'warn() { :; }; systemctl() { :; }; restore_prev_code() { :; }; update_mark_clear() { :; }',
        _extract_func(script, "update_sig_drop"), _extract_func(script, "update_rescue"),
        "trap update_rescue EXIT", "exit 3",
    ])
    r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30,
                       env={"PATH": "/usr/bin:/bin", "AWG_UPDATE_CLEANUP": str(drop)})
    assert r.returncode == 3, r.stdout + r.stderr
    assert _left(drop) == (True, False)


def test_the_trap_of_the_second_half_drops_the_signature_only(tmp_path, drop):
    host = _Cross(tmp_path, new="5.0.1", prev="5.0.0", floor="5.0.0")
    with (tmp_path / "hook.sh").open("a", encoding="utf-8") as f:
        f.write('validate_config() { die "config.validate() не прошёл"; }\n')
    r = host.run("__post_update", "0", env={"AWG_UPDATE_CLEANUP": str(drop)})
    assert r.returncode == 1 and host.whose() == "old", r.stdout + r.stderr
    assert _left(drop) == (True, False)


def test_a_folder_of_the_installer_is_left_as_it_was(tmp_path):
    """Установщик просит убрать каталог: на отказе его не трогают (подписи службы хоста при нём нет)."""
    base = Path(tempfile.mkdtemp(dir="/tmp", prefix="awgt-sig-"))
    try:
        (base / "awg-bot.tgz").write_bytes(b"DUMMY")
        (base / "awg-bot.tgz.sig").write_bytes(b"DUMMY")
        stage = sig.Stage(tmp_path, keys=False)
        stage.tgz = base / "awg-bot.tgz"
        r = stage.run(env={"AWG_UPDATE_CLEANUP": str(base)})
        assert r.returncode == 1, r.stdout + r.stderr
        assert sorted(p.name for p in base.iterdir()) == ["awg-bot.tgz", "awg-bot.tgz.sig"]
    finally:
        shutil.rmtree(base, ignore_errors=True)


# ── отметка отказа первой половины для агента ────────────────────────────────

def _locked(tmp_path, monkeypatch, **env):
    """cmd_update с настоящими замком и снятием отметки установщика (обвязка test_update_mark_on_exit);
    архив установки подписан — ворота подписи его пропускают."""
    stage = sig.Stage(tmp_path)
    stage.sign(monkeypatch)
    (tmp_path / "data").mkdir(exist_ok=True)
    monkeypatch.setattr(sig, "FUNCS", (*sig.FUNCS, "update_lock", "update_mark_clear"))
    mark = tmp_path / "data" / "update-first-failed"
    return stage, mark, {"UPDATE_LOCK": str(tmp_path / "update.lock"), "UPDATE_EARLY_FAIL": str(mark), **env}


def test_a_refusal_before_the_stop_leaves_the_mark_for_the_agent(tmp_path, monkeypatch, drop):
    stage, mark, env = _locked(tmp_path, monkeypatch)
    stage.tgz = drop
    r = stage.run(env=env)
    assert r.returncode == 1, r.stdout + r.stderr
    assert mark.exists(), "отказ первой половины не оставил агенту отметки"
    assert not (tmp_path / "data" / "update-running").exists()


def test_the_next_installer_takes_the_mark_of_the_last_one_away(tmp_path, monkeypatch):
    stage, mark, env = _locked(tmp_path, monkeypatch)
    mark.write_text("5.0.1\n", encoding="utf-8")
    r = stage.run(env=env)                                 # доходит до остановки службы
    assert stage.stopped(), r.stdout + r.stderr
    assert not mark.exists(), "отметка прошлого установщика пережила следующий"


def test_a_no_on_the_question_is_not_a_refusal(tmp_path, monkeypatch):
    stage, mark, env = _locked(tmp_path, monkeypatch)
    monkeypatch.setattr(sig, "FUNCS", (*sig.FUNCS, "reserve_after_note", "reserve_after_gate"))
    env["BASH_FUNC_bot_tool%%"] = '() { echo "DUMMY pair warning"; return 0; }'
    r = stage.run(env=env, typed="n")
    assert r.returncode == 0 and stage.stopped() == [], r.stdout + r.stderr
    assert not mark.exists()
