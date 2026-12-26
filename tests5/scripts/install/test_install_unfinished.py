"""Установщик поверх окружения кода без файла окружения службы хоста: установка прежней линии (4.2.x)
узнаётся по версии стоящего кода (ниже 5.0.0 или не прочитать), а первая установка 5.x, оборванная до
записи роли, идёт веткой остатка, и повтор команды установки её доводит.

Цена ошибки: человек исправил причину обрыва (чужой пользователь части, отказ useradd), повторил команду —
и получил ложное «здесь прежняя линия, только переносом», без пути вперёд, кроме сноса руками.
"""
from __future__ import annotations

import shutil

import pytest

from tests5.kit.shell import fake_cmd
from tests5.scripts.install import test_install_existing as existing

pytestmark = pytest.mark.unit


def _through_remainder() -> str:
    """Раздел прошлой установки вместе с веткой остатка — до создания каталогов новой установки."""
    src = existing.INSTALLER.read_text(encoding="utf-8")
    start, end = "# ── прошлая установка", 'log "создаю каталоги'
    assert start in src and end in src, "не нашли раздел прошлой установки и остатка — тест устарел"
    return "ASSUME_YES=0\n" + src[src.index(start):src.index(end)]


@pytest.fixture
def host(tmp_path, monkeypatch):
    monkeypatch.setattr(existing, "_existing_install_fragment", _through_remainder)
    return existing._Host(tmp_path)


def _unfinished(host, version: str) -> None:
    """Окружение кода собрано, роль не записана: core.env нет, раскладка настроек — новая."""
    host.installed(version, "server")
    shutil.rmtree(host.etc / "core")


def test_an_unfinished_first_install_of_the_new_line_is_finished_by_the_same_command(host):
    _unfinished(host, "5.0.0")
    r = host.run(["y"], tgz=host.archive("5.0.0"))
    assert r.returncode == 0, r.stdout + r.stderr
    assert "ОШИБКА" not in r.stderr and "Что делаем?" not in r.stderr, r.stderr
    assert "CONTINUE_FRESH_INSTALL" in r.stdout, r.stdout
    assert not host.install.exists(), "остаток кода не убран — установка не пойдёт с нуля"
    assert host.etc.is_dir() and host.data.is_dir(), "ветка остатка тронула настройки или данные"
    assert host.updates() == [], host.calls()


@pytest.mark.parametrize("version", ["4.2.0", "4.2.0.3", None], ids=["old-code", "old-hotfix", "unknown-version"])
def test_the_previous_line_is_known_by_its_code_and_an_unknown_version_is_not_taken_for_the_new_one(host, version):
    _unfinished(host, version or "5.0.0")
    if version is None:
        (host.install / "awgbot" / "__version__.py").unlink()
    src = host.tmp / "src"
    (src / "install/lib").mkdir(parents=True)
    (src / "install/lib/upgrade42-switch.sh").write_text("")
    (src / "awg-bot.sh").write_text('echo "MOVE $2"; exit 1\n')
    before = host.snapshot()
    r = host.run(["y"], tgz=host.archive("5.0.0"), src_root=src)
    assert r.returncode == 1 and r.stderr.startswith("[install:ОШИБКА]") is (version is None), r.stdout + r.stderr
    assert host.snapshot() == before and host.changes() == [], host.calls()
    assert "CONTINUE_FRESH_INSTALL" not in r.stdout
    # версия не прочитана — отказ своими словами, а не номером из пустоты; прочитана — дальше решает перенос
    assert "awg-bot v " not in r.stderr and ("MOVE go" in r.stdout) is (version is not None), r.stdout + r.stderr


# ── посреди переноса с 4.2 ────────────────────────────────────────────────────

def _torn(host, code: str) -> None:
    """Что лежит на месте кода: новый код без роли, с ролью или ничего (прежний убран, новый ещё не лёг)."""
    host.installed("5.0.0", "server")
    if code != "whole":
        shutil.rmtree(host.etc / "core")
    if code == "none":
        shutil.rmtree(host.install)
        host.install.mkdir()


def _mover(host):
    src = host.unpacked_delivery("5.0.0")
    (src / "install/lib").mkdir(parents=True)
    (src / "install/lib/upgrade42-switch.sh").write_text("")
    (src / "awg-bot.sh").write_text('echo "MOVE $2"; exit 1\n')
    return src


def _marks(host, *names: str) -> None:
    for name in names:
        at = host.root / "var/lib/awg-u42" / name
        at.parent.mkdir(parents=True, exist_ok=True)
        at.write_text("")


@pytest.mark.parametrize("tty", [True, False])
@pytest.mark.parametrize("code", ["none", "bare", "whole"])
@pytest.mark.parametrize("marks, word", [(("armed",), "inactive"), (("COMMIT", "armed"), "failed"), (("COMMIT", "prev/files.tar"), "inactive"),
                                         (("lock",), "active"), (("lock",), "deactivating")])
def test_an_unfinished_move_is_never_taken_for_a_remainder(host, code, marks, word, tty):
    """Ветка остатка без терминала сама отвечает «да» и ставит с нуля поверх данных прежней версии."""
    _torn(host, code)
    _marks(host, *marks)
    fake_cmd(host.bin / "systemctl", f'echo "systemctl $*" >> "$CALLS"; [ "$1 $2" != "is-active awg-u42-switch.service" ] || echo {word}\n')
    before = host.snapshot()
    r = host.run(["y"], tgz=host.archive("5.0.0"), src_root=_mover(host), tty=tty)
    assert r.returncode == 1 and "MOVE go" in r.stdout and "CONTINUE_FRESH_INSTALL" not in r.stdout, r.stdout + r.stderr
    assert host.snapshot() == before and [c for c in host.changes() if "is-active" not in c] == [], host.calls()


def test_a_finished_move_is_an_ordinary_install(host):
    _torn(host, "whole")
    _marks(host, "COMMIT", "report.txt", "lock")
    r = host.run(["3"], tgz=host.archive("5.0.0"), src_root=_mover(host))
    assert "Что делаем?" in r.stderr and "MOVE" not in r.stdout, r.stdout + r.stderr


def test_a_gateway_is_not_joined_in_the_middle_of_a_move(host):
    _torn(host, "whole")
    _marks(host, "armed")
    r = host.run([], tgz=host.archive("5.0.0"), src_root=_mover(host), join="DUMMY")
    assert r.returncode == 1 and "не закончен перенос" in r.stderr and "MOVE" not in r.stdout, r.stdout + r.stderr


# ── прежняя линия без рабочего окружения Python и её данные без кода ────────

def _through_remainder_yes() -> str:
    return _through_remainder().replace("ASSUME_YES=0\n", "ASSUME_YES=1\n", 1)


def _old_line_db(path, *, version: int = 0, table: str = "clients") -> None:
    """База SQLite: номер схемы (`PRAGMA user_version`) и одна таблица. У прежней линии номера нет (0), а таблица
    профилей — `clients`; у 5.x номер ставится с первого запуска."""
    import sqlite3
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    try:
        con.execute(f"CREATE TABLE {table} (id INTEGER PRIMARY KEY, name TEXT)")
        con.execute(f"INSERT INTO {table} (name) VALUES ('DUMMY')")
        con.execute(f"PRAGMA user_version = {int(version)}")
        con.commit()
    finally:
        con.close()


def _broken_venv(host) -> None:
    """Окружение Python прежней линии не исполняется: интерпретатор системы снят обновлением ОС, ссылка висит."""
    py = host.install / "venv" / "bin" / "python"
    py.unlink()
    py.symlink_to(host.tmp / "нет" / "python3.12")


@pytest.mark.parametrize("how", ["tty", "no-tty", "yes"])
def test_the_previous_line_with_a_dead_python_is_refused_in_words_and_its_code_stays(host, monkeypatch, how):
    """4.2.x, у которой окружение Python не исполняется, — не остаток: ветка остатка без терминала и с --yes
    отвечала «да» сама, стирала код прежней версии и клала 5.x поверх её настроек и данных. Агент такую базу не
    открывает, а перенос без кода прежней версии уже невозможен — хост без пути вперёд, кроме сноса с данными."""
    if how == "yes":
        monkeypatch.setattr(existing, "_existing_install_fragment", _through_remainder_yes)
    existing._previous_line(host, "server")
    _broken_venv(host)
    _old_line_db(host.data / "bot.db")
    before = host.snapshot()
    r = host.run(["y"], tgz=host.archive("5.0.0"), tty=how == "tty")
    assert r.returncode == 1 and r.stderr.startswith("[install:ОШИБКА]"), r.stdout + r.stderr
    assert "v4.2.0" in r.stderr and str(host.install / "venv" / "bin" / "python") in r.stderr, \
        f"отказ не называет версию и окружение, которое чинить: {r.stderr}"
    assert "CONTINUE_FRESH_INSTALL" not in r.stdout, "установка пошла поверх прежней линии"
    assert host.snapshot() == before and host.changes() == [], f"отказ что-то изменил: {host.calls()}"
    assert (host.install / "awgbot" / "__version__.py").is_file(), "код прежней версии стёрт"


@pytest.mark.parametrize("code", ["none", "remainder"], ids=["no-code", "code-without-version"])
@pytest.mark.parametrize("how", ["tty", "no-tty", "yes"])
def test_data_of_the_previous_line_without_its_code_is_refused_before_anything(host, monkeypatch, code, how):
    """4.2 сняли с сохранением данных (или от кода остался каталог без версии): чистая установка 5.x поверх её
    базы ставила ядро AWG, резолвер и юниты, а агент затем отказывал на базе — перенос больше не предлагался."""
    import shutil
    if how == "yes":
        monkeypatch.setattr(existing, "_existing_install_fragment", _through_remainder_yes)
    existing._previous_line(host, "server")
    shutil.rmtree(host.install)
    if code == "remainder":
        (host.install / "awgbot").mkdir(parents=True)
        (host.install / "awgbot" / "__main__.py").write_text("# остаток\n", encoding="utf-8")
    _old_line_db(host.data / "bot.db")
    before = host.snapshot()
    r = host.run(["y"], tgz=host.archive("5.0.0"), tty=how == "tty")
    assert r.returncode == 1 and r.stderr.startswith("[install:ОШИБКА]"), r.stdout + r.stderr
    assert str(host.data) in r.stderr, f"отказ не называет каталог данных: {r.stderr}"
    assert "CONTINUE_FRESH_INSTALL" not in r.stdout, "чистая установка пошла поверх данных прежней линии"
    assert host.snapshot() == before and host.changes() == [], f"отказ что-то изменил: {host.calls()}"


@pytest.mark.parametrize("db", ["new-line", "empty", "foreign", "none"])
def test_data_that_is_not_of_the_previous_line_does_not_stop_a_fresh_install(host, db):
    """База 5.x (номер схемы есть, таблица профилей та же), пустой файл, чужая база без номера — не прежняя линия:
    установка идёт, как шла. Ложный отказ оставил бы без установки хост, где 5.x снесли без данных, или чужой
    файл с тем же именем."""
    import shutil
    host.installed("5.0.0", "server")
    shutil.rmtree(host.install)
    shutil.rmtree(host.etc / "core")
    target = host.data / "bot.db"
    if db == "new-line":
        _old_line_db(target, version=7)
    elif db == "empty":
        target.write_bytes(b"")
    elif db == "foreign":
        _old_line_db(target, table="notes")
    r = host.run([], tgz=host.archive("5.0.0"))
    assert r.returncode == 0 and "ОШИБКА" not in r.stderr, r.stdout + r.stderr
    assert "CONTINUE_FRESH_INSTALL" in r.stdout, f"установка не пошла: {r.stdout + r.stderr}"
    assert host.updates() == [], host.calls()


@pytest.mark.parametrize("how", ["no-tty", "yes"])
def test_a_remainder_of_the_new_line_without_its_python_is_cleaned_as_before(host, monkeypatch, how):
    """Остаток первой установки 5.x (код новой линии, окружение не собралось, роли нет) — ветка остатка, как
    раньше: без терминала и с --yes убирается без вопроса, данные и настройки на месте, установка идёт."""
    if how == "yes":
        monkeypatch.setattr(existing, "_existing_install_fragment", _through_remainder_yes)
    _unfinished(host, "5.0.0")
    _broken_venv(host)
    _old_line_db(host.data / "bot.db", version=7)
    r = host.run([], tgz=host.archive("5.0.0"), tty=False)
    assert r.returncode == 0 and "ОШИБКА" not in r.stderr, r.stdout + r.stderr
    assert "CONTINUE_FRESH_INSTALL" in r.stdout, r.stdout
    assert not host.install.exists(), "остаток кода не убран — установка не пойдёт с нуля"
    assert (host.data / "bot.db").is_file() and host.etc.is_dir(), "ветка остатка тронула данные или настройки"
