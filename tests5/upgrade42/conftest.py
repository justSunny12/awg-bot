"""Установки 4.2.0 из `tests5/fixtures/db420`: база восстанавливается из дампа один раз на процесс прогона, тесту — копия."""
from __future__ import annotations

import gzip
import shutil
import sqlite3
from collections.abc import Callable
from pathlib import Path

import pytest

from tests5.kit.arch import ROOT

DB420 = ROOT / "tests5" / "fixtures" / "db420"
SETS = ("big", "clean", "gateway_host", "gateways", "pair_one_admin", "pair_two_admins", "users")


def role_of(name: str) -> str:
    return "gateway" if name == "gateway_host" else "server"


def dump(name: str) -> str:
    plain = DB420 / name / "base.sql"
    return plain.read_text(encoding="utf-8") if plain.is_file() else \
        gzip.decompress((DB420 / name / "base.sql.gz").read_bytes()).decode()


def build(path: Path, script: str) -> Path:
    con = sqlite3.connect(path)
    try:
        con.executescript(script)
    finally:
        con.close()
    return path


@pytest.fixture(scope="session")
def _built(tmp_path_factory) -> Callable[[str], Path]:
    where, made = tmp_path_factory.mktemp("db420"), {}

    def base(name: str) -> Path:
        if name not in made:
            made[name] = build(where / f"{name}.db", dump(name))
        return made[name]
    return base


@pytest.fixture
def base420(_built, tmp_path) -> Callable[[str], Path]:
    """База набора отдельным файлом теста: `base420("users")` → путь к `bot.db`."""
    def base(name: str) -> Path:
        return Path(shutil.copy(_built(name), tmp_path / "bot.db"))
    return base


@pytest.fixture
def edit() -> Callable[..., None]:
    """Правка базы тестом: каждая строка — свой оператор, итог — в файле без журналов."""
    def run(path: Path, *sql: str) -> None:
        con = sqlite3.connect(path)
        try:
            for one in sql:
                con.execute(one)
            con.commit()
        finally:
            con.close()
    return run


AT = "2026-12-20T04:00:00+03:00"
ADMIN = 100000001                                        # администратор всех наборов (README фикстур)


@pytest.fixture
def ask() -> Callable[..., list[tuple]]:
    """Запрос к любой базе мимо программы: ожидания тесты считают сами."""
    def run(path: Path, sql: str, *args: object) -> list[tuple]:
        con = sqlite3.connect(path)
        try:
            return con.execute(sql, args).fetchall()
        finally:
            con.close()
    return run
