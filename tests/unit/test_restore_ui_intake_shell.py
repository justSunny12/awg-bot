"""`awg-bot restore`: файл приёма следов интерфейса бота (`state/ui-in.json`, его кладёт
слияние копии другой линии) раскладывается рядом с живой базой тем же порядком, что
остальные файлы: подготовка рядом с целью, замена под ловушкой, откат при отказе.

Прогоняется настоящая cmd_restore (bash) с подменами из test_restore_safety.

Цена ошибки: файл, положенный мимо отката, — после отменённого восстановления бот
забирает меню копии поверх живых; файл, не положенный вовсе, — на новом сервере меню
копии не доезжают.
"""
from __future__ import annotations

import io
import stat
import tarfile

import pytest

from tests.unit.test_restore_safety import NEW, OLD, Host, run, script    # noqa: F401 — приспособление

pytestmark = pytest.mark.unit
__all__ = ["script"]

INTAKE = b'{"format": "awg-bot-ui/1", "ui_state": [], "state": {}, "scope": "all", "at": "x"}'


def _with_intake(h: Host) -> None:
    """Копия хоста `h` с файлом приёма в state/ — как после слияния другой линии."""
    with tarfile.open(h.plain, mode="r:gz") as src:
        members = [(m, src.extractfile(m).read()) for m in src.getmembers()]
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for m, raw in members + [(tarfile.TarInfo("state/ui-in.json"), INTAKE)]:
            m.size = len(raw)
            m.mode = 0o600
            tar.addfile(m, io.BytesIO(raw))
    h.plain.write_bytes(buf.getvalue())


def test_the_intake_of_the_copy_is_laid_next_to_the_live_base(script, tmp_path):
    h = Host(tmp_path)
    _with_intake(h)
    r = run(script, h, "--yes", str(h.src))
    assert r.returncode == 0, r.stderr
    assert (h.data / "ui-in.json").read_bytes() == INTAKE
    assert stat.S_IMODE((h.data / "ui-in.json").stat().st_mode) == 0o600
    assert h.live() == NEW and h.leftovers() == []


def test_without_an_intake_in_the_copy_nothing_is_laid(script, tmp_path):
    h = Host(tmp_path)
    assert run(script, h, "--yes", str(h.src)).returncode == 0
    assert not (h.data / "ui-in.json").exists()


def test_a_refused_swap_takes_the_intake_back_with_the_rest(script, tmp_path):
    h = Host(tmp_path)
    _with_intake(h)
    r = run(script, h, "--yes", str(h.src), mv_fail_at=3)      # 1, 2 — база; 3 — файл приёма
    assert r.returncode != 0
    assert not (h.data / "ui-in.json").exists(), "отменённое восстановление оставило меню копии боту"
    assert h.live() == OLD and h.leftovers() == []
