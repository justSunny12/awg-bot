"""Идентичность профилей через слой базы и помощник тестов: чтения по файлу
базы для плана восстановления и сверки слияния (`profiles_besides_tg`,
`client_tgs`) и `tests/identkit.py` на всех видах цели — сервисы, база,
соединение, путь к файлу.

Цена ошибки: помощник, который пишет мимо слоя базы, — тест проверяет не тот
путь, что продукт (без триггеров журнала и крючков коммита); чтение по файлу,
которое считает служебный профиль или профиль администратора «чужим», —
восстановление на чистый сервер называет его занятым.
"""
from __future__ import annotations

import sqlite3

import pytest

from awgbot.common import config
from awgbot.infra.db import Database
from tests import identkit

pytestmark = pytest.mark.integration


def test_profiles_besides_one_telegram_skip_the_service_profile_and_count_the_unbound(services, make_active_client):
    con = sqlite3.connect(services.db.path)
    try:
        assert Database.profiles_besides_tg(con, config.ADMIN_ID) == 0, "служебный профиль посчитан"
        make_active_client(name="Админ", tg_id=int(config.ADMIN_ID))
        assert Database.profiles_besides_tg(con, config.ADMIN_ID) == 0, "профиль администратора посчитан чужим"
        make_active_client(name="Вера", tg_id=7100)
        services.create_client("Ждёт", 1, "year", 0)
        assert Database.profiles_besides_tg(con, config.ADMIN_ID) == 2, "ждущий приглашения профиль не посчитан"
        assert Database.profiles_besides_tg(con, 7100) == 2
    finally:
        con.close()


def test_client_telegrams_by_file_name_every_profile(services, make_active_client):
    vera = make_active_client(name="Вера", tg_id=7100)
    wait = services.create_client("Ждёт", 1, "year", 0)
    con = sqlite3.connect(services.db.path)
    try:
        got = Database.client_tgs(con)
    finally:
        con.close()
    assert got[vera.id] == (7100, "Вера") and got[wait.client_id] == (None, "Ждёт")
    assert services.db.get_service_client_id() in got, "служебный профиль выпал"


def test_bind_and_read_telegram_through_the_services_the_database_and_a_file(services, make_active_client):
    c = make_active_client(name="Вера", tg_id=7100)
    assert identkit.tg_of(services, c.id) == 7100 and identkit.profile_of_tg(services.db, 7100) == c.id
    identkit.bind_telegram(services, c.id, 7200, name="Вера К.", username="vera", seen_at="2026-11-01T00:00:00+03:00")
    got = services.db.get_client(c.id)
    assert (got.tg_id, got.tg_name, got.tg_username, got.tg_name_at) == \
        (7200, "Вера К.", "vera", "2026-11-01T00:00:00+03:00")
    assert identkit.tg_label_of(services.db.path, c.id) == "Вера К."
    assert identkit.profile_of_tg(services.db.path, 7100) is None and identkit.profile_of_tg(services.db.path, 7200) == c.id
    identkit.bind_telegram(services.db, c.id, 7200, name="Вера")
    got = services.db.get_client(c.id)
    assert (got.tg_name, got.tg_username, got.tg_name_at) == ("Вера", "vera", "2026-11-01T00:00:00+03:00"), \
        "непереданные поля привязки изменились"
    identkit.unbind_telegram(services, c.id)
    assert services.db.get_client(c.id).tg_id is None and identkit.tg_of(services, c.id) is None
    assert identkit.tg_of(services, 999_999) is None, "профиля нет — не None"


def test_writes_through_the_database_reach_its_commit_subscribers(services, make_active_client):
    """Запись помощника на базе — тем же путём, что продукт: подписчики коммита её видят."""
    c = make_active_client(name="Вера", tg_id=7100)
    kinds = []
    services.db.set_commit_hook(kinds.append)
    try:
        identkit.bind_telegram(services, c.id, 7300)
    finally:
        services.db.set_commit_hook(None)
    assert kinds, "запись помощника прошла мимо транзакции базы"


def test_bind_on_a_file_and_on_a_connection(tmp_path, services, make_active_client):
    c = make_active_client(name="Вера", tg_id=7100)
    copy = tmp_path / "copy.db"
    src, dst = sqlite3.connect(services.db.path), sqlite3.connect(str(copy))
    src.backup(dst)
    src.close()
    identkit.bind_telegram(copy, c.id, 7400, name="Копия")
    assert identkit.tg_of(copy, c.id) == 7400 and identkit.tg_label_of(dst, c.id) == "Копия"
    identkit.bind_telegram(dst, c.id, 7500)
    dst.commit()
    dst.close()
    assert identkit.tg_of(str(copy), c.id) == 7500
    assert services.db.get_client(c.id).tg_id == 7100, "запись в копию задела рабочую базу"


def test_invite_of_a_waiting_profile_opens_it_and_dies_on_acceptance(services):
    created = services.create_client("Ждёт", 1, "year", 0)
    other = services.create_client("Другой", 1, "year", 0)
    assert identkit.invite_live(services, created.client_id)
    assert identkit.invite_opens(services, created.invite_code, created.client_id)
    assert identkit.invite_opens(services.db.path, created.invite_code, created.client_id), "по файлу код не открыл"
    assert not identkit.invite_opens(services.db, created.invite_code, other.client_id), "код открыл чужой профиль"
    assert not identkit.invite_opens(services.db.path, other.invite_code, created.client_id)
    assert services.activate_client(created.invite_code, 7600).ok
    assert not identkit.invite_live(services.db.path, created.client_id), "принятый код остался"
    assert not identkit.invite_opens(services, created.invite_code, created.client_id)
    assert not identkit.invite_opens(services.db.path, created.invite_code, created.client_id)
    assert identkit.invite_live(services.db.path, other.client_id), "чужой код погас вместе с принятым"


def test_handover_of_a_device_opens_it_and_dies_on_acceptance(services, make_active_client):
    owner = make_active_client(name="Вера", tg_id=7100)
    dc = services.add_device(owner.id, "Телефон")
    second = services.add_device(owner.id, "Планшет")
    assert not identkit.handover_live(services, dc.device_id)
    code = services.make_device_friendly(dc.device_id)
    assert identkit.handover_live(services.db, dc.device_id) and not identkit.handover_live(services, second.device_id)
    assert identkit.handover_opens(services.db, code, dc.device_id)
    assert identkit.handover_opens(services.db.path, code, dc.device_id), "по файлу код не открыл"
    assert not identkit.handover_opens(services, code, second.device_id), "код открыл чужое устройство"
    assert services.activate_friend(code, tg_id=7700).ok
    assert not identkit.handover_live(services.db.path, dc.device_id), "код принятой передачи остался"
    assert not identkit.handover_opens(services.db.path, code, dc.device_id)


def test_a_target_that_is_not_a_base_is_refused():
    with pytest.raises(TypeError):
        identkit.tg_of(object(), 1)
