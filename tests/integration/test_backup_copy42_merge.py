"""Копия 4.2.0 после шага схемы — план и слияние, как у копии своей версии, и кто администратор.

Что проверяется на копии набора `users` (`tests/fixtures/db420/`), переведённой шагом в
распакованном каталоге (`tools.restore_merge --migrate`):
- та же линия базы (тот же сервер после обновления): основа — текущая база, слияние
  проходит, план — «та же линия»;
- другая линия (чистый сервер и сервер со своими профилями): основа — база копии;
- администратор результата. Шаг над копией идёт с номером из окружения копии, поэтому
  в базе копии роль `admin` — у её администратора. Слияние оставляет окружение с номером
  текущего администратора (на той же линии — текущее окружение и текущая база целиком),
  а старт службы ведёт роль за номером окружения: после старта администратор один — тот,
  что в итоговом окружении, — на любой линии, как у копии своей версии.

Цена ошибки: две истины администратора после копии другой линии — роль у человека из
копии, вход в бота у здешнего; на той же линии — откат смены администратора копией.
"""
from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path

import pytest

from awgbot.agent.backups import _accept
from awgbot.common import config as cfg
from awgbot.domain.backup import meta
from awgbot.infra.db import Database
from tests.integration import _copy42 as c42

pytestmark = pytest.mark.integration

STEP, REV = _accept.code_base()
COPY_ADMIN = 100000001                 # администратор в окружении копий наборов (README фикстур)
HERE = 555000555                       # администратор этого сервера, другой


class Server:
    """Текущий сервер: база, app.yaml, env и каталоги конфигов во временной папке."""

    def __init__(self, root: Path, db_path: Path, admin: int) -> None:
        self.root, self.db = root, db_path
        self.conf = root / "conf"
        self.awg = root / "awg"
        self.gwroot = root / "root"
        for d in (self.conf, self.awg, self.gwroot):
            d.mkdir(parents=True, exist_ok=True)
        self.env = root / "env"
        self.env.write_text(f"BOT_TOKEN=DUMMY-BOT-HERE\nADMIN_ID={admin}\n", encoding="utf-8")

    def merge(self, copy: Path) -> dict:
        from awgbot.domain.backup import mergeports
        return mergeports.restore(str(copy), cur_db=str(self.db), conf_dir=str(self.conf), env_path=str(self.env),
                         awg_dir=str(self.awg), root_dir=str(self.gwroot), client_if="awg0")


def _stepped(tmp_path: Path) -> Path:
    from tools import restore_merge
    copy = c42.unpack("users", tmp_path / "copy")
    assert restore_merge.main(["--migrate", str(copy)]) == 0
    assert c42.head(c42.base_of(copy)) == (STEP, REV)
    return copy


def _admins(path: Path) -> list[tuple[str, ...]]:
    """Участники с ролью admin: их привязки «поставщик:номер» по порядку."""
    con = sqlite3.connect(str(path))
    try:
        out = []
        for (pid,) in con.execute("SELECT participant_id FROM participant_roles WHERE role = 'admin' ORDER BY 1"):
            out.append(tuple(f"{p}:{s}" for p, s in con.execute(
                "SELECT provider, subject FROM identities WHERE participant_id = ? ORDER BY provider, subject",
                (pid,))))
        return out
    finally:
        con.close()


def _start(path: Path, admin: int, monkeypatch) -> None:
    """Что делает с администратором старт службы над итоговой базой: номер — из окружения."""
    from awgbot.domain.services import Services
    monkeypatch.setattr(cfg, "ADMIN_ID", admin)
    db = Database(str(path))
    try:
        db.migrate_schema()
        db.init_schema()
        Services(db).ensure_admin_client()
    finally:
        db.close()


def _env_admin(copy: Path) -> int:
    return int(meta.env_admin_id((copy / "state" / "env").read_bytes()))


def test_on_the_same_line_the_current_base_and_administrator_stay(tmp_path, monkeypatch, fake_awg):
    """Тот же сервер после обновления, администратор сменён перенастройкой: копия 4.2.0 его
    не возвращает — основа и окружение текущие, после старта администратор — здешний."""
    copy = _stepped(tmp_path)
    live = tmp_path / "live" / "bot.db"
    live.parent.mkdir()
    shutil.copyfile(c42.base_of(c42.unpack("users", tmp_path / "orig")), live)
    monkeypatch.setattr(cfg, "ADMIN_ID", COPY_ADMIN)
    db = Database(str(live))
    try:
        db.migrate_schema()                               # обновление этого сервера на 5.0
        db.init_schema()
        db.admin_sync(HERE)                               # смена администратора перенастройкой
    finally:
        db.close()
    srv = Server(tmp_path / "live", live, HERE)
    shutil.copytree(copy / "state" / "conf", srv.conf, dirs_exist_ok=True)
    before = _admins(live)
    assert before[0][-1] == f"telegram:{HERE}"
    report = srv.merge(copy)
    assert report["line"] == "same"
    res = c42.base_of(copy)
    assert _admins(res) == before, "на той же линии участники — текущие"
    assert _env_admin(copy) == HERE
    _start(res, _env_admin(copy), monkeypatch)
    assert _admins(res) == before


@pytest.mark.parametrize("busy", [False, True], ids=["clean", "foreign"])
def test_on_another_line_the_administrator_after_the_start_is_the_one_of_the_final_env(busy, tmp_path,
                                                                                       monkeypatch, fake_awg):
    from awgbot.domain.services import Services
    copy = _stepped(tmp_path)
    live = tmp_path / "live" / "bot.db"
    live.parent.mkdir()
    monkeypatch.setattr(cfg, "ADMIN_ID", HERE)
    db = Database(str(live))
    db.init_schema()
    s = Services(db)
    created = s.create_client("Админ", 0, "year", 0)
    assert s.activate_client(created.invite_code, HERE).ok
    if busy:
        other = s.create_client("Пётр", 0, "year", 0)
        assert s.activate_client(other.invite_code, 2002).ok
    db.close()
    srv = Server(tmp_path / "live", live, HERE)
    report = srv.merge(copy)
    assert report["line"] == ("foreign" if busy else "clean")
    res = c42.base_of(copy)
    # до старта роль — у администратора копии: шаг шёл с номером её окружения
    assert [a for a in _admins(res) if f"telegram:{COPY_ADMIN}" in a], _admins(res)
    assert _env_admin(copy) == HERE, "в итоговом окружении — здешний номер"
    _start(res, _env_admin(copy), monkeypatch)
    got = _admins(res)
    assert len(got) == 1 and f"telegram:{HERE}" in got[0] and "cli:root" in got[0], got
    assert not any(f"telegram:{COPY_ADMIN}" in a for a in got)
