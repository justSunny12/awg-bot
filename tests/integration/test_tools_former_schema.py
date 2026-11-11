"""Инструменты терминала на базе прежней схемы — в окне между подменой кода и первым
стартом службы (шаги схемы исполняет только он): откат или повтор обновления после
сорвавшегося шага, восстановление, ручной запуск.

Правило: инструмент, по ответу которого скрипт решает, пускать ли действие, на такой
базе не отвечает «свободен» по пустым таблицам владельцев. `tools/rsvbusy.py` нужен,
чтобы пропустить законный откат, — он читает прежнюю общую таблицу теми же ключами и
отвечает то же, что ответил бы прежний код. `tools/rsvafter.py` (предупреждение о паре)
нужен второй половине обновления с версии, которая его не знала, — он тоже читает
сторону второго сервера из прежней таблицы. Справочные — молчат и не падают:
`tools.gwkit.join_version` (выпуск для
сверки поставки — пусто, как «база не читается»), `tools.restore_release` (есть ли
digest выпуска — нет). `tools/first_device.py` отказывает словами «сначала запусти
сервис». База — дамп установки 4.2.0 из tests/fixtures/db420/.

Цена ошибки: сторож, ответивший «свободен», пока пользователи этого сервера у резерва,
пускает откат, который уносит из-под гостя код и данные; инструмент, упавший
трассировкой, — для скрипта тот же «не помеха»."""
from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from awgbot.agent.kernel import migrate  # noqa: F401 — таблица шагов раньше модуля шага (он берёт её типы)
from awgbot.agent.kernel.steps import s001
from awgbot.common import config
from tests.integration.test_migrate_420 import _restore

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parents[2]


def _set(path: Path, key: str, value: str) -> None:
    con = sqlite3.connect(str(path))
    try:
        con.execute(f"UPDATE {s001.FORMER} SET value = ? WHERE key = ?", (value, key))
        assert con.total_changes == 1, key
        con.commit()
    finally:
        con.close()


@pytest.fixture()
def former(tmp_path, monkeypatch):
    """Сервер 4.2.0 в паре с «Beta»: база прежней раскладки — в каталоге данных установки."""
    db = _restore("pair_two_admins", tmp_path / "bot.db")
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "DB_PATH", db)
    return db


def _busy(capsys, *args: str) -> tuple[int, str, str]:
    from tools import rsvbusy
    code = rsvbusy.main(["откат", "--kind", *args])
    cap = capsys.readouterr()
    return code, cap.out, cap.err


@pytest.mark.parametrize("key, value, kind, why", [
    ("rsv_out", '{"state": "away"}', "away", "пользователи этого сервера сейчас у резерва «Beta» — сначала их возврат"),
    ("rsv_in", '{"state": "serving"}', "guest", "здесь сейчас пользователи и бот «Beta» — сначала их возврат к нему"),
], ids=["away", "guest"])
def test_the_busy_guard_reads_the_former_table(former, capsys, key, value, kind, why):
    _set(former, key, value)
    assert _busy(capsys) == (3, f"{kind}\n{why}\n", "")


def test_the_busy_guard_sees_the_wait_in_the_former_table(former, capsys):
    _set(former, "rsv_out", '{"state": "home", "await_merge": true}')
    code, out, err = _busy(capsys)
    assert code == 3 and out.startswith("wait\n") and "«Beta»" in out and "AWG_RESERVE_IGNORE_WAIT=1" in out, out
    assert err == ""


def test_a_free_server_of_the_former_schema_is_free(former, capsys):
    assert _busy(capsys) == (0, "", "")


def _content(path: Path) -> tuple[int, list[str]]:
    con = sqlite3.connect(str(path))
    try:
        return int(con.execute("PRAGMA user_version").fetchone()[0]), list(con.iterdump())
    finally:
        con.close()


def test_the_former_table_is_read_only(former, capsys):
    """Ни строки, ни схемы, ни номера: шаги схемы исполняет только старт службы. (Режим
    журнала WAL ставит соединение слоя базы, как и прежде; у живой базы он уже такой.)"""
    _set(former, "rsv_out", '{"state": "away"}')
    was = _content(former)
    assert _busy(capsys)[0] == 3
    assert _content(former) == was, "сторож тронул базу прежней схемы"


def test_the_after_note_reads_the_second_server_from_the_former_table(former, capsys):
    """Вторая половина обновления 4.2.0 → 4.9.0: «откуда» — прежняя версия и её линия,
    выпуск и линия «Beta» (4.2.0, 4.0.0) — из прежней таблицы, ответ по существу."""
    from tools import rsvafter
    assert rsvafter.main(["4.9.0", "4.9.0", "4.2.0", "4.0.0"]) == 0
    assert capsys.readouterr() == (
        "Пара с сервером «Beta» останется, но резерв работать не будет: выпуски серверов окажутся "
        "несовместимы (здесь v4.9.0, там v4.2.0). Заработает, когда «Beta» обновится до v4.9.0\n", "")
    # тот же вызов «откуда — установленный код» (4.9.0): линии уже разные, действие ничего не меняет
    assert rsvafter.main(["4.9.0", "4.9.0"]) == 0
    assert capsys.readouterr() == ("", "")


def test_the_join_version_is_unknown_on_the_former_base(former):
    from tools import gwkit
    assert gwkit.join_version() == ""


def test_the_first_device_asks_to_start_the_service(former, monkeypatch, capsys):
    from tests.conftest import _CONF_COPY
    from tools import first_device
    monkeypatch.setattr(config, "CONF_DIR", _CONF_COPY)
    assert first_device.main(["--no-qr"]) == 1
    cap = capsys.readouterr()
    assert cap.err == "База прежней схемы — сначала запусти сервис и повтори.\n" and cap.out == ""


def test_the_release_check_of_a_restore_sees_no_installed_release(former):
    from tools import restore_release
    assert restore_release._installed_release() is False


def test_the_database_layer_tells_the_former_layout_and_reads_it_on_request(former, tmp_path):
    from awgbot.infra.db import Database
    db = Database(str(former))
    try:
        assert db.state_former() is True
        con = sqlite3.connect(str(former))
        try:
            want = con.execute(f"SELECT value FROM {s001.FORMER} WHERE key = 'rsv_in'").fetchone()[0]
        finally:
            con.close()
        assert db.get_state_former("rsv_in") == want
        assert db.get_state_former("move_notified") is None, "ключа нет в прежней таблице — None, а не чужое"
    finally:
        db.close()
    fresh = Database(str(tmp_path / "fresh.db"))
    try:
        fresh.init_schema()
        assert fresh.state_former() is False
    finally:
        fresh.close()
