"""Администратор установки — участник с ролью: роль и терминал идут за окружением.

Шаг схемы заводит участника-администратора на обновлённой установке; на свежей
шаг не исполняется, а перенастройка меняет администратора в окружении — роль
`admin` и привязку терминала сервера выдаёт старт службы (`ensure_admin_client`).

Цена ошибки: свежая установка без роли администратора — права по ролям не
узнают её администратора вовсе; роль у прежнего администратора после смены —
два администратора, один из которых им быть перестал.
"""
from __future__ import annotations

import pytest

from awgbot.common import config

pytestmark = pytest.mark.integration


def _admin(db) -> list[tuple[str, str]]:
    return [(str(r[0]), str(r[1])) for r in db._connection().execute(
        "SELECT i.provider, i.subject FROM participant_roles r JOIN identities i ON i.participant_id = r.participant_id "
        "WHERE r.role = 'admin' ORDER BY i.provider, i.subject")]


def test_a_fresh_install_gets_its_admin_role_and_terminal_at_start(services, db, monkeypatch):
    monkeypatch.setattr(config, "ADMIN_ID", 4242)
    cid = services.ensure_admin_client()
    assert db.get_client(cid).tg_id == 4242
    assert _admin(db) == [("cli", "root"), ("telegram", "4242")]
    before = list(db._connection().iterdump())
    assert services.ensure_admin_client() == cid, "повторный старт — тот же профиль"
    assert list(db._connection().iterdump()) == before, "повторный старт ничего не пишет"


def test_the_role_follows_the_admin_of_the_environment(services, db, monkeypatch):
    monkeypatch.setattr(config, "ADMIN_ID", 4242)
    old = services.ensure_admin_client()
    monkeypatch.setattr(config, "ADMIN_ID", 5151)                # перенастройка: администратор — другой аккаунт
    new = services.ensure_admin_client()
    assert new != old and _admin(db) == [("cli", "root"), ("telegram", "5151")]
    assert db._connection().execute("SELECT COUNT(*) FROM participant_roles WHERE role = 'admin'").fetchone()[0] == 1
    assert db.get_client(old).tg_id == 4242, "прежний администратор остаётся пользователем со своим профилем"


def test_an_existing_user_who_becomes_the_admin_keeps_one_participant(services, db, make_active_client, monkeypatch):
    user = make_active_client(name="Аня", tg_id=7001)
    monkeypatch.setattr(config, "ADMIN_ID", 7001)
    assert services.ensure_admin_client() == user.id
    assert _admin(db) == [("cli", "root"), ("telegram", "7001")]
    assert db._connection().execute("SELECT COUNT(*) FROM participants").fetchone()[0] == 1


def test_without_an_admin_in_the_environment_nothing_is_granted(db):
    assert db.admin_sync(0) is False
    assert db._connection().execute("SELECT COUNT(*) FROM participant_roles").fetchone()[0] == 0
