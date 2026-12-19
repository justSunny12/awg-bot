"""Установки 4.2.0 из `tests5/fixtures/db420`: база восстанавливается из дампа один раз на процесс прогона, тесту — копия."""
from __future__ import annotations

import gzip
import shutil
import sqlite3
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from awgbot.upgrade42.move.db import NewBase
from awgbot.upgrade42.rules.net import Window
from awgbot.upgrade42.rules.people import Owner
from awgbot.upgrade42.rules.server import server
from awgbot.upgrade42.source.conf import Conf
from awgbot.upgrade42.source.db import Base
from awgbot.upgrade42.source.state import read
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


SERVERS = ("big", "clean", "gateways", "pair_one_admin", "pair_two_admins", "users")
# Таблицы, пустые во всех снятых наборах: строки с разным значением в каждой колонке — перепутанные колонки видны.
FULL = (
    "INSERT INTO clients_histories VALUES (4, 90, 777000, 'Ушедший', 3, 5, 0, 'h-created', 'h-arch', 'deleted')",
    "INSERT INTO clients_histories VALUES (6, 91, NULL, 'Без аккаунта', 1, 0, 0, 'h-created2', 'h-arch2', 'upgraded')",
    "INSERT INTO clients_histories VALUES (7, 92, 777001, 'Прежний', 2, NULL, 0, 'h-created3', 'h-arch3', NULL)",
    "INSERT INTO client_block_histories VALUES (2, 3, 16, 'b-arch', 'unblocked')",
    "INSERT INTO client_block_histories VALUES (9, 90, 1, 'b-arch2', 'deleted')",
    "DELETE FROM client_block_histories WHERE id = 9",
    "INSERT INTO devices_histories VALUES (11, 301, 90, 'Телефон', 'pub-h', '10.8.1.201', 8, 5000, 'd-created', 'd-arch', 'deleted')",
    "INSERT INTO devices_histories VALUES (12, 302, NULL, 'Ноутбук', 'pub-h2', '10.8.1.202', 0, 0, 'd-created2', 'd-arch2', NULL)",
    "INSERT INTO devices_histories VALUES (13, 303, 91, 'Планшет', 'pub-h3', '10.8.1.203', NULL, 7000, 'd-created3', 'd-arch3', 'upgraded')",
    "INSERT INTO device_friend_histories VALUES (3, 301, 90, 777002, 'FsecretCode1', 'active', 'f-arch', 'deleted')",
    "INSERT INTO device_friend_histories VALUES (5, 302, 91, NULL, 'FsecretCode2', 'pending', 'f-arch2', NULL)",
    "INSERT INTO client_subscription_histories VALUES (2, 3, 's-start', 's-end', 'year', 'expired', 's-arch', 'renewed')",
    "INSERT INTO client_grace_histories VALUES (2, 3, 1, 86400, 'g-arch', 'renewed')",
    "INSERT INTO client_pause_histories VALUES (2, 3, 'p-since', 7, 5, 28, 'user', 'p-end', 'p-arch', 'resumed')",
    "INSERT INTO client_quota_histories VALUES (8, 4, 900, 100, 1, 'q-arch', 'month')",
    "INSERT INTO server_traffic_monthly VALUES (1, '2026-10', 1001, 1002, 'st-arch')",
    "INSERT INTO traffic_monthly VALUES (1, 2, 3, '2026-10', 2001, 2002, 2003, 2004, 'tm-arch')",
    "INSERT INTO rf_samples VALUES (2, 3001, 3002, 'rf-at')",
    "INSERT INTO migration_cohort VALUES (3)",
    "UPDATE device_traffic SET traffic_limit = 4001, traffic_rx_month = 4002, traffic_tx_month = 4003, "
    "traffic_rx_period = 4004, traffic_tx_period = 4005, rf_rx_month = 4006, rf_tx_month = 4007, last_handshake = 4008, "
    "missing_count = 4009 WHERE device_id = 2",
    "UPDATE devices SET routing_on = 1 WHERE id IN (2, 5)",
)


@pytest.fixture
def old420(base420, edit) -> Callable[[str], Path]:
    """Набор сервера или `full` — `users`, где заполнены и таблицы, пустые у всех наборов."""
    def old(name: str) -> Path:
        path = base420("users" if name == "full" else name)
        if name == "full":
            edit(path, *FULL)
        return path
    return old


@pytest.fixture
def move_all(tmp_path) -> Callable[..., Path]:
    """Перенести базу сервера: путь к новой; что стало с ключами — `run.keys`."""
    def run(old: Path, window: Window = Window("", ""), conf: dict[str, Any] | None = None,
            feeds: bool = True) -> Path:
        new = tmp_path / "agent.db"
        new.unlink(missing_ok=True)
        with NewBase(new, "server") as out, Base(old) as base:
            moved = server(base, read(base), Conf(conf or {}), Owner(ADMIN, "123456789"), window, AT, feeds)
            for rows in moved.rows:
                out.put(rows)
        run.keys = moved.keys                                  # type: ignore[attr-defined]
        return new
    return run


@pytest.fixture
def at_host(_built, tmp_path):
    """Хост с установкой набора: `at_host("users")` → `host.Host`."""
    from tests5.upgrade42.host import Host
    return lambda name: Host(tmp_path / "host", name, _built(name))
