"""Процесс открытия на пакете `pkg4`: прежняя версия записи — отказ до разбора;
номер администратора гостя — из его базы после журнала, а не из пакета; старт
гостя на этом номере роль администратора в реплике не трогает.

Окружение — `Box` из test_rsvopen (скрипт зоны и DNS подменены, хранилище —
временное).

Цена ошибки: пакет прежнего выпуска, прочитанный по новой раскладке, — гость из
чужих полей; номер не той привязки — гость без «администратора как пользователя»,
а его старт отдаёт роль другому участнику, и правка уходит основе решением гостя;
гость без администратора в зоне — бот основы, которому никто не может отвечать.
"""
from __future__ import annotations

import hashlib
import sqlite3

import pytest

from awgbot.agent.identity.model import BindingRef
from awgbot.agent.identity.ops import Identity
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.db import Kernel
from awgbot.common import config
from awgbot.infra import rsvzone
from awgbot.infra.db import Database
from awgbot.infra.rsvproc import guestadmin
from awgbot.util.rsvpkg import bot as pkgbot, seal, vpn as pkgvpn
from tests import pkg4kit
from tests.integration.test_rsvopen import ADMIN, LIVE, Box, box

pytestmark = pytest.mark.integration
__all__ = ["box"]


def _tg(subject: int) -> BindingRef:
    return BindingRef(provider="telegram", subject=str(subject), label="", handle="")


def _replica_with(box: Box, admin: list[int] | None) -> bytes:
    """Реплика, где у администратора привязки `admin` в этом порядке появления (None —
    участника с ролью нет вовсе)."""
    db = Database(str(box.tmp / "src-admin.db"))
    db.init_schema()
    cid = db.create_client("Аня", 3, "2026-01-01T00:00:00+03:00", "2099-01-01T00:00:00+03:00", "INV-DUMMY")
    db.activate_client(cid, 9000)
    path = db.path
    db.close()
    if admin is not None:
        kernel = Kernel(path)
        try:
            Identity(kernel, clock=Clock(), completes={}).admin_put([_tg(s) for s in admin])
        finally:
            kernel.close()
    return pkgbot.replica(path)


def _env(box: Box) -> str:
    return (box.run_dir / "env").read_text(encoding="utf-8")


# ── прежний пакет ────────────────────────────────────────────────────────────

def test_a_package_of_the_prior_record_is_refused_before_anything_is_read(box):
    blob = bytearray(box.blob)
    blob[4] = seal.FORMAT - 1
    body = bytes(blob[:-32])
    prior = body + hashlib.blake2b(body, digest_size=32, person=seal._PERSON).digest()
    (config.DATA_DIR / "reserve" / "guest.pkg").write_bytes(prior)
    assert box.open(**box.points(1)) == 1
    assert box.out == f"fail пакет: {seal.PRIOR}\n", box.out
    assert rsvzone.open_status().get("pre_m") == "1" and box.calls == []


# ── администратор гостя ──────────────────────────────────────────────────────

def test_one_account_of_the_administrator_names_the_guest_administrator(box):
    assert box.open(**box.points(1), set_record=False) == 0, box.out
    assert _env(box).endswith(f"ADMIN_ID={ADMIN}\n")


@pytest.mark.parametrize("accounts", [[701, 702], [702, 701]], ids=["smaller-first", "bigger-first"])
def test_of_two_accounts_the_oldest_binding_names_the_guest_administrator(box, accounts):
    box.replica = _replica_with(box, accounts)
    box.write_package()
    assert box.open(**box.points(1), set_record=False) == 0, box.out
    assert _env(box).endswith(f"ADMIN_ID={accounts[0]}\n"), _env(box)


@pytest.mark.parametrize("admin", [None, []], ids=["no-holder", "no-telegram"])
def test_without_a_telegram_account_of_the_administrator_the_zone_is_not_raised(box, admin):
    box.replica = _replica_with(box, admin)
    box.write_package()
    assert box.open(**box.points(1), set_record=False) == 1
    assert box.out.splitlines()[-1] == f"fail {guestadmin.NO_ADMIN}", box.out
    assert "take" not in box.kinds() and not (box.run_dir / "env").exists()
    assert rsvzone.open_status().get("pre_m") == "", "ключ основы уже собран — отказ не до M"


def test_the_administrator_is_read_after_the_journal_step(box, monkeypatch):
    """Журнал мог сменить привязки после снимка: номер — по базе после него (журнал здесь —
    подмена шага, которая меняет привязку администратора в базе хранилища)."""
    from tools import rsvopen
    path = box.run_dir / "data" / "bot.db"

    def journal(k, jrn, *, button):
        con = sqlite3.connect(path)
        try:
            con.execute("UPDATE identities SET subject = '808' WHERE provider = 'telegram' AND subject = ?",
                        (str(ADMIN),))
            con.commit()
        finally:
            con.close()
        return {}
    monkeypatch.setattr(rsvopen, "_journal", journal)
    vpn = pkgvpn.build([("awg0", LIVE)], admin=[], dns=[], upstreams=[], tz="")
    box.write_package(parts=pkg4kit.parts(vpn, jrn={"v": 1, "line": "DUMMY", "e": 1, "i": 0}))
    assert box.open(**box.points(1), set_record=False) == 0, box.out
    assert _env(box).endswith("ADMIN_ID=808\n"), _env(box)


def test_the_store_base_is_not_rewritten_by_reading_the_administrator(box):
    assert box.open(**box.points(1), set_record=False) == 0, box.out
    assert (box.run_dir / "data" / "bot.db").read_bytes() == box.replica
    assert sorted(p.name for p in (box.run_dir / "data").iterdir()) == ["bot.db"], "рядом с базой — файлы журнала"


# ── старт гостя ──────────────────────────────────────────────────────────────

def _roles_and_accounts(path) -> tuple[list, list]:
    con = sqlite3.connect(path)
    try:
        roles = con.execute("SELECT participant_id, role FROM participant_roles ORDER BY 1, 2").fetchall()
        accounts = con.execute("SELECT id, participant_id, subject FROM identities WHERE provider = 'telegram' "
                               "ORDER BY id").fetchall()
        return roles, accounts
    finally:
        con.close()


def test_the_guest_start_keeps_the_administrator_role_and_accounts_of_the_replica(box, monkeypatch):
    from awgbot.domain.services import Services
    box.replica = _replica_with(box, [702, 701])
    box.write_package()
    assert box.open(**box.points(1), set_record=False) == 0, box.out
    path = box.run_dir / "data" / "bot.db"
    before = _roles_and_accounts(path)
    admin = before[0][0][0]
    assert before[0] == [(admin, "admin")] and [a[2] for a in before[1] if a[1] == admin] == ["702", "701"], before
    monkeypatch.setattr(config, "_ENV_ADMIN_ID", int(_env(box).rsplit("ADMIN_ID=", 1)[1]))
    monkeypatch.setattr(config, "GUEST", True)
    db = Database(str(path))
    try:
        db.init_schema()
        Services(db).ensure_admin_client()
    finally:
        db.close()
    assert _roles_and_accounts(path) == before
