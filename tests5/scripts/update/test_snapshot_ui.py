"""awg-bot.sh: хранилище бота в снимке данных и вид хранилища как повод для снимка
(install/lib/rollback.sh, ui_kind и ui_store_drop в install/lib/updver.sh).

Хранилище бота (`ui.db` в каталоге данных бота) едет в каждом снимке разделом `ui/`:
sha256, расчёт места, проверка, раскладка рядом, замена по правилу базы. Пустой раздел
значит «на момент снимка хранилища не было» — возврат убирает появившееся позже.
Отложенные `ui.db.broken-*` снимок не берёт, возврат не трогает. Вид хранилища —
строка `UI_KIND` маяка; у новой поставки он другой, чем у прежнего кода (у прежнего
строки нет — тоже другой), — снимок снимается и хранилище прежнего вида уходит с
места: новый бот его не откроет, а шагов схемы у него нет. У новой поставки строки
нет — обновление отменено.

Цена ошибки: хранилище не вернулось или вернулось не тем — бот прежней версии над
показом новой (или вовсе не открывает его); хранилище, которого не было, осталось —
то же; хранилище прежнего вида на месте после смены вида — новый бот выходит без
перезапуска и не поднимается никогда. Скрипт настоящий целиком.
"""
from __future__ import annotations

import hashlib
import shutil
from pathlib import Path

import pytest

from tests5.kit.shell import core_value, put_core_env
from tests5.scripts.update.test_update_guard import UI_KIND, _exe
from tests5.scripts.update.test_update_prev_data import _Cross, _files

pytestmark = pytest.mark.unit

STORE = {"ui.db": b"DUMMY store of the old bot", "ui.db-wal": b"DUMMY old wal"}
BROKEN = "ui.db.broken-1700000000"


class _Ui(_Cross):
    """Установка после первой половины обновления (по умолчанию — через версию совместимости) с
    хранилищем бота и отложенной битой копией рядом; `store=False` — хранилища ещё нет."""

    def __init__(self, tmp: Path, *, store: bool = True, **kw):
        super().__init__(tmp, **kw)
        self.ui = tmp / core_value("BOT_DATA_DIR").lstrip("/")
        self.ui.mkdir(parents=True, exist_ok=True)
        if store:
            for name, raw in STORE.items():
                (self.ui / name).write_bytes(raw)
        (self.ui / BROKEN).write_bytes(b"DUMMY broken store")
        self.store_before = _files(self.ui)

    def kinds(self, *, new: str | None, old: str | None) -> None:
        """Вид хранилища в маяке новой поставки и прежнего кода; None — строки нет."""
        for root, kind in ((self.inst, new), (self.inst / ".prev-code", old)):
            line = f'UI_KIND = "{kind}"\n' if kind is not None else ""
            (root / "awgbot" / "core" / "compat.py").write_text(
                f'COMPAT_FLOOR = "5.0.0"\nSCHEMA_STEP = 0\n{line}', encoding="utf-8")

    def bot_lived(self) -> None:
        """Бот новой версии поработал: хранилище переписано, у него свои хвосты, рядом новая битая копия."""
        (self.ui / "ui.db").write_bytes(b"DUMMY store of the new bot")
        (self.ui / "ui.db-wal").unlink(missing_ok=True)
        (self.ui / "ui.db-shm").write_bytes(b"DUMMY new shm")
        (self.ui / "ui.db.broken-1800000000").write_bytes(b"DUMMY broken later")

    def rollback(self):
        return self.run("rollback", typed="rollback")


def _dir(tmp_path: Path, name: str) -> Path:
    (tmp_path / name).mkdir()
    return tmp_path / name


def _within_line(tmp_path: Path, **kw) -> _Ui:
    return _Ui(tmp_path, new="5.0.1", prev="5.0.0", floor="5.0.0", **kw)


# ── снимок ───────────────────────────────────────────────────────────────────

def test_the_snapshot_carries_the_bot_store_with_its_sha256_and_without_the_broken_copy(tmp_path):
    host = _Ui(tmp_path)
    host.post_update()
    assert _files(host.snap / "ui") == STORE
    meta = host.meta()
    for name in STORE:
        assert meta["SHA"][f"ui/{name}"] == hashlib.sha256(STORE[name]).hexdigest(), name
    listed = {str(p.relative_to(host.snap)) for p in host.snap.rglob("*") if p.is_file()} - {"meta"}
    assert set(meta["SHA"]) == listed
    assert _files(host.ui) == host.store_before, "снимок тронул хранилище на месте"


def test_no_store_at_the_snapshot_leaves_an_empty_section(tmp_path):
    host = _Ui(tmp_path, store=False)
    host.post_update()
    assert (host.snap / "ui").is_dir() and not any((host.snap / "ui").iterdir())


def test_the_bot_store_counts_towards_the_space_the_snapshot_needs(tmp_path):
    host = _Ui(tmp_path)
    _exe(host.bin / "df", "#!/bin/sh\necho 'Filesystem 1024-blocks Used Available Capacity Mounted on'\n"
                          "echo '/dev/DUMMY 100000 50000 50000 50% /'\n")
    big = host.ui / "ui.db"
    _exe(host.bin / "du", f'#!/bin/sh\ncase "$2" in "{big}") echo "40000 $2"; exit 0 ;; esac\nexec /usr/bin/du "$@"\n')
    r = host.run("__post_update", "0")
    assert r.returncode == 1 and f"для снимка данных не хватает места в {host.inst}: нужно" in r.stderr, \
        r.stdout + r.stderr
    assert not host.snap.exists() and _files(host.ui) == host.store_before


def test_a_snapshot_without_its_store_section_is_refused(tmp_path):
    host = _Ui(tmp_path, store=False).sealed()
    (host.snap / "ui").rmdir()
    r = host.rollback()
    assert r.returncode == 1 and "не сошёлся с записанным sha256: ui" in r.stderr, r.stdout + r.stderr
    assert host.whose() == "new"


# ── возврат ──────────────────────────────────────────────────────────────────

def test_rollback_brings_the_store_back_byte_for_byte_and_leaves_the_broken_copies(tmp_path):
    host = _Ui(tmp_path).sealed()
    host.bot_lived()
    r = host.rollback()
    assert r.returncode == 0, r.stdout + r.stderr
    got = _files(host.ui)
    assert {k: v for k, v in got.items() if ".broken-" not in k} == STORE
    assert got[BROKEN] == host.store_before[BROKEN] and "ui.db.broken-1800000000" in got
    assert not list(host.ui.parent.glob(".*prev-data-*")), "стадия хранилища осталась рядом"


def test_a_store_that_did_not_exist_at_the_snapshot_is_removed(tmp_path):
    host = _Ui(tmp_path, store=False).sealed()
    host.bot_lived()
    r = host.rollback()
    assert r.returncode == 0, r.stdout + r.stderr
    assert sorted(_files(host.ui)) == [BROKEN, "ui.db.broken-1800000000"]


def test_the_guard_brings_the_store_back_the_same_way(tmp_path):
    host = _Ui(tmp_path)
    host.post_update()
    host.bot_lived()
    host.guard()
    assert {k: v for k, v in _files(host.ui).items() if ".broken-" not in k} == STORE
    assert not host.snap.exists() and host.whose() == "old"


# ── вид хранилища — повод для снимка ─────────────────────────────────────────

@pytest.mark.parametrize("old", ["awg-bot-ui/1", None], ids=["other-kind", "no-line"])
def test_another_store_kind_takes_the_snapshot_and_removes_the_old_store(tmp_path, old):
    host = _within_line(tmp_path)
    host.kinds(new=UI_KIND, old=old)
    r = host.post_update()
    assert host.meta()["PREV"] == "5.0.0" and _files(host.snap / "ui") == STORE
    assert "хранит данные бота в другом виде" in r.stderr, r.stderr
    assert _files(host.ui) == {BROKEN: host.store_before[BROKEN]}, "хранилище прежнего вида осталось на месте"
    run = [c for c in host.log() if c.startswith("systemd-run")]
    assert len(run) == 1 and run[0].endswith("__update_guard"), host.log()


def test_on_the_gateway_another_store_kind_changes_nothing_and_the_return_lays_no_bot_folder(tmp_path):
    """Хранилища бота на шлюзе нет: смена его вида не повод для снимка, а возврат со снимком по другому поводу не
    заводит каталог данных бота."""
    within = _within_line(_dir(tmp_path, "within"))
    put_core_env(within.etc, "gateway")
    within.kinds(new=UI_KIND, old="awg-bot-ui/1")
    r = within.post_update()
    assert r.returncode == 0 and not within.snap.exists(), r.stdout + r.stderr
    cross = _Ui(_dir(tmp_path, "cross"))
    shutil.rmtree(cross.ui)
    put_core_env(cross.etc, "gateway")
    cross.post_update()
    assert cross.snap.exists() and not cross.ui.exists()
    cross.guard()
    assert cross.whose() == "old" and not cross.ui.exists(), "возврат завёл на шлюзе каталог данных бота"


def test_after_a_store_kind_change_the_guard_brings_the_old_store_back(tmp_path):
    host = _within_line(tmp_path)
    host.kinds(new=UI_KIND, old="awg-bot-ui/1")
    host.post_update()
    host.bot_lived()
    host.guard()
    assert {k: v for k, v in _files(host.ui).items() if ".broken-" not in k} == STORE and host.whose() == "old"


def test_the_same_store_kind_takes_no_snapshot_and_keeps_the_store(tmp_path):
    host = _within_line(tmp_path)
    r = host.post_update()
    assert not host.snap.exists() and "снимок данных" not in r.stdout + r.stderr
    assert _files(host.ui) == host.store_before


def test_a_wipe_takes_no_snapshot_for_a_store_kind_change(tmp_path):
    host = _within_line(tmp_path)
    host.kinds(new=UI_KIND, old="awg-bot-ui/1")
    r = host.run("__post_update", "1")
    assert r.returncode == 1 and "запусти: sudo awg-bot reconfigure" in r.stderr, r.stdout + r.stderr
    assert not host.snap.exists()


@pytest.mark.parametrize("cross", [False, True], ids=["within-line", "crossing-the-floor"])
def test_a_kind_line_missing_from_the_new_code_cancels_the_update(tmp_path, cross):
    host = _Ui(tmp_path) if cross else _within_line(tmp_path)
    host.kinds(new=None, old=UI_KIND)
    r = host.run("__post_update", "0")
    assert r.returncode == 1, r.stdout + r.stderr
    assert "вид хранилища бота поставки не прочитан" in r.stderr, r.stderr
    assert not host.snap.exists() and "install_unit" not in host.log()
    assert host.whose() == "old" and _files(host.ui) == host.store_before


@pytest.mark.parametrize("old, gone", [(UI_KIND, False), (None, True)], ids=["same-kind", "no-line"])
def test_crossing_the_floor_removes_the_store_only_when_its_kind_changes(tmp_path, old, gone):
    host = _Ui(tmp_path)
    (host.inst / ".prev-code" / "awgbot" / "core" / "compat.py").write_text(
        'COMPAT_FLOOR = "4.0.0"\nSCHEMA_STEP = 0\n' + (f'UI_KIND = "{old}"\n' if old else ""), encoding="utf-8")
    host.post_update()
    assert _files(host.snap / "ui") == STORE
    assert (_files(host.ui) == {BROKEN: host.store_before[BROKEN]}) is gone
