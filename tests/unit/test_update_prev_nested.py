"""awg-bot.sh: снимок и пара выпуска, унесённые первой половиной 4.2.0 в
каталог прежнего кода, вторая половина новой версии кладёт на место.

Первая половина обновления исполняется установленным скриптом. Скрипт 4.2.0
снимков не знает и отодвигает в `.prev-code` всё, кроме окружений и кода
удержания, — вместе с `.prev-data` и `.release`, если они остались после
возврата на 4.2.0. Внутри прежнего кода старый снимок уехал бы в новый (место
вдвое, секреты прошлого снимка — внутри нового), а возврат кода споткнулся бы о
каталог с тем же именем. Код 4.2.0 не правится: правило его первой половины
берётся из тега, вторая половина — настоящий скрипт этой копии.
"""
from __future__ import annotations

import re
import shutil
import subprocess

import pytest

from tests.botscript import ROOT
from tests.unit.test_update_prev_data import OLD, _Cross

pytestmark = pytest.mark.unit


def _kept_by_the_old_first_half() -> set[str]:
    """Имена, которые первая половина v4.2.0 оставляет на месте при отодвигании кода."""
    if not shutil.which("git"):
        pytest.skip("нет git")
    done = subprocess.run(["git", "-C", str(ROOT), "show", f"v{OLD}:install/lib/update.sh"], capture_output=True,
                          timeout=20)
    if done.returncode != 0:
        pytest.skip(f"в этой копии нет тега v{OLD}")
    text = done.stdout.decode("utf-8")
    body = text[text.index("cmd_update() {"):]
    line = re.search(r'find "\$INSTALL_DIR" -mindepth 1 -maxdepth 1 ([^\n]*)\\\n[^\n]*-exec mv -t "\$UPDATE_PREV"', body)
    assert line, "в первой половине v4.2.0 не найдено отодвигание кода"
    return set(re.findall(r"! -name (\S+)", line.group(1)))


def _old_first_half(host: _Cross) -> None:
    """После возврата на 4.2.0 у установки остались снимок и пара выпуска; первая половина
    4.2.0 отодвигает их вместе с кодом — по своему правилу из тега."""
    kept = _kept_by_the_old_first_half()
    stage = host.tmp / "was-installed"
    (stage / ".prev-data" / "db").mkdir(parents=True)
    (stage / ".prev-data" / "meta").write_text("PREV=4.1.0\nVERSION=4.2.0\nAT=1\n", encoding="utf-8")
    (stage / ".prev-data" / "db" / "bot.db").write_bytes(b"DUMMY database of an old snapshot")
    (stage / ".release").mkdir()
    (stage / ".release" / "version").write_text("4.2.0\n", encoding="utf-8")
    for p in stage.iterdir():
        if p.name not in kept:
            shutil.move(str(p), str(host.inst / ".prev-code" / p.name))


def test_the_first_half_of_4_2_0_takes_the_snapshot_and_the_pair_with_the_code():
    kept = _kept_by_the_old_first_half()
    assert ".prev-data" not in kept and ".release" not in kept and ".prev-code" in kept


def test_the_second_half_takes_them_out_of_the_old_code(tmp_path):
    host = _Cross(tmp_path)
    _old_first_half(host)
    assert (host.inst / ".prev-code" / ".prev-data" / "meta").exists()
    r = host.run("__post_update", "0")
    assert r.returncode == 0, r.stdout + r.stderr
    assert not (host.inst / ".prev-code" / ".prev-data").exists() and not (host.inst / ".prev-code" / ".release").exists()
    assert "снимок данных v4.1.0 убран: новое обновление" in r.stdout, r.stdout
    assert host.meta()["PREV"] == OLD, "снимок этого обновления не снят"
    # фиксация: прежний код уходит в снимок — без снимка прошлого внутри
    host.mark(host.new)
    host.guard("--alive")
    assert (host.snap / "code" / "whose").read_text(encoding="utf-8") == "old"
    assert not (host.snap / "code" / ".prev-data").exists(), "старый снимок запечатан внутрь нового"


def test_a_snapshot_already_in_place_wins_over_the_one_inside_the_old_code(tmp_path):
    host = _Cross(tmp_path, new="5.0.1", prev="5.0.0", floor="5.0.0")
    _old_first_half(host)
    (host.snap / "db").mkdir(parents=True)
    (host.snap / "meta").write_text("PREV=4.2.0\nVERSION=5.0.0\nAT=1\n", encoding="utf-8")
    r = host.run("__post_update", "0")
    assert r.returncode == 0, r.stdout + r.stderr
    assert not (host.inst / ".prev-code" / ".prev-data").exists()
