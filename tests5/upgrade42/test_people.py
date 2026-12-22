"""Люди и устройства: кто есть кто после переноса, у кого права и какие ссылки ещё открываются.

Цена ошибки: роль администратора у чужого человека; владелец, который перестал видеть свои устройства; держатель,
ставший владельцем; разосланные приглашения, которые больше не работают.
"""
from __future__ import annotations

import importlib
from hashlib import sha256

import pytest

from awgbot.agent.identity.model import purpose_of
from awgbot.agent.kernel.db import Kernel
from awgbot.upgrade42.errors import MoveError
from awgbot.upgrade42.move.db import NewBase
from awgbot.upgrade42.rules.people import Owner, people
from awgbot.upgrade42.source.db import Base

from tests5.people.identity.conftest import World

from .conftest import ADMIN, AT, SERVERS

BOT = "telegram:123456789"


def sha(code: str) -> str:
    return sha256(code.encode()).hexdigest()


@pytest.fixture
def move(tmp_path):
    """Перенести людей базы: путь к новой базе и что отдали правила."""
    def run(old, admin=ADMIN):
        new = tmp_path / "agent.db"
        with NewBase(new, "server") as out, Base(old) as base:
            got = people(base, Owner(admin, "123456789"), AT)
            for rows in got.rows:
                out.put(rows)
        return new, got
    return run


@pytest.mark.parametrize("name", SERVERS)
def test_every_person_becomes_one_participant_with_his_account_and_profile(base420, move, ask, name):
    old = base420(name)
    new, got = move(old)
    was = ask(old, "SELECT id, tg_id, tg_name, tg_username, activation_status, created_at FROM clients "
                   "WHERE tg_id IS NOT NULL ORDER BY id")
    assert got.admin_had_profile and len(was) >= 1
    assert ask(new, "SELECT c.id, i.subject, i.label, i.handle, i.seen_by, p.name, p.created_at, i.created_at, i.seen_at "
                    "FROM clients c JOIN participants p ON p.id = c.participant_id "
                    "JOIN identities i ON i.participant_id = p.id AND i.provider = 'telegram' ORDER BY c.id") \
        == [(i, str(tg), label, handle, BOT if status == "active" or tg == ADMIN else None, "", at, at, None)
            for i, tg, label, handle, status, at in was]
    assert ask(new, "SELECT id FROM participants ORDER BY id") == [(n,) for n in range(1, len(was) + 1)], "номера — с единицы, как у базы"
    assert ask(new, "SELECT COUNT(*) FROM identities") == [(len(was) + 1,)], "сверх привязок людей — только терминал"


@pytest.mark.parametrize("name", SERVERS)
def test_profiles_keep_their_numbers_and_words(base420, move, ask, name):
    old = base420(name)
    sql = "SELECT id, name, device_limit, activation_status, is_service, created_at, kind FROM clients ORDER BY id"
    assert ask(move(old)[0], sql) == ask(old, sql) != []


@pytest.mark.parametrize("name", SERVERS)
def test_the_only_admin_is_the_one_of_the_environment_and_he_has_the_terminal(base420, move, ask, name):
    new, _ = move(base420(name))
    assert ask(new, "SELECT i.provider, i.subject, r.role FROM participant_roles r "
                    "JOIN identities i USING (participant_id) ORDER BY i.id") \
        == [("telegram", str(ADMIN), "admin"), ("cli", "root", "admin")]


def test_an_admin_without_a_profile_is_a_person_of_his_own(base420, move, ask):
    old = base420("users")
    new, got = move(old, admin=555)
    assert not got.admin_had_profile
    assert ask(new, "SELECT p.name, p.created_at, i.provider, i.subject, i.seen_by FROM participant_roles r "
                    "JOIN participants p ON p.id = r.participant_id JOIN identities i ON i.participant_id = p.id "
                    "ORDER BY i.id") == [("", AT, "telegram", "555", BOT), ("", AT, "cli", "root", None)]
    people_ = ask(old, "SELECT COUNT(*) FROM clients WHERE tg_id IS NOT NULL")[0][0]
    assert ask(new, "SELECT COUNT(*) FROM participants") == [(people_ + 1,)]
    assert ask(new, "SELECT COUNT(*) FROM clients WHERE participant_id IS NOT NULL") == [(people_,)]


def test_who_never_came_is_not_marked_as_one_the_bot_may_write_to(base420, edit, move, ask):
    old = base420("users")
    edit(old, "UPDATE clients SET activation_status = 'pending' WHERE tg_id IN (200000101, 100000001)")
    new, _ = move(old)
    assert ask(new, "SELECT subject, seen_by FROM identities WHERE subject IN ('200000101', '100000001') ORDER BY subject") \
        == [("100000001", BOT), ("200000101", None)]


def test_an_account_without_a_number_is_a_refusal(base420, edit, move, tmp_path):
    old = base420("users")
    edit(old, "UPDATE clients SET tg_id = 'x-private' WHERE id = 3")
    with pytest.raises(MoveError) as e:
        move(old)
    assert (e.value.what, e.value.why) == ("clients.tg_id", "value") and "x-private" not in str(e.value)
    assert [p.name for p in tmp_path.iterdir()] == ["bot.db"]


# ── коды ────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("name", SERVERS)
def test_waiting_codes_open_the_same_targets_and_no_other_code_lives(base420, move, ask, name):
    old = base420(name)
    new, got = move(old)
    want = {(sha(c), "profile", i) for i, c in ask(old, "SELECT id, invite_code FROM clients "
                                                        "WHERE activation_status = 'pending' AND invite_code <> ''")}
    want |= {(sha(c), "holder", i) for i, c in ask(old, "SELECT device_id, friend_code FROM device_friend "
                                                        "WHERE friend_status = 'pending' AND friend_code <> ''")}
    assert set(ask(new, "SELECT code_sha256, purpose, target_id FROM claims")) == want
    assert set(ask(new, "SELECT mode, expires_at, created_by, created_at FROM claims")) \
        <= {("", None, "system:upgrade42", AT)}
    assert got.same_code == 0
    if name == "users":
        assert len(want) == 5
        assert ask(old, "SELECT COUNT(*) FROM clients WHERE invite_code <> '' AND activation_status = 'active'") == [(1,)], \
            "в наборе есть мёртвый код принятого профиля — есть что не переносить"


def test_codes_that_mean_nothing_are_left_behind(base420, edit, move, ask):
    old = base420("users")
    edit(old, "UPDATE clients SET invite_code = '' WHERE id = 13", "UPDATE clients SET invite_code = NULL WHERE id = 14",
         "UPDATE device_friend SET friend_status = 'active'")
    assert ask(move(old)[0], "SELECT purpose, target_id FROM claims ORDER BY target_id") == [("profile", 15), ("profile", 16)]


def test_one_code_for_two_targets_goes_to_the_first_profile(base420, edit, move, ask):
    old = base420("users")
    edit(old, "UPDATE clients SET invite_code = 'CsameCode123' WHERE id IN (13, 15)",
         "UPDATE device_friend SET friend_code = 'CsameCode123'")
    new, got = move(old)
    assert got.same_code == 2
    assert ask(new, "SELECT purpose, target_id FROM claims WHERE code_sha256 = ?", sha("CsameCode123")) == [("profile", 13)]


# ── устройства ──────────────────────────────────────────────────────────────

@pytest.mark.parametrize("name", SERVERS)
def test_devices_keep_keys_addresses_owners_and_holders(base420, move, ask, name):
    old = base420(name)
    sql = ("SELECT id, client_id, private_key, public_key, preshared_key, address, iface, twin_of, created_at, "
           "holder_client_id FROM devices ORDER BY id")
    was = ask(old, sql)
    assert ask(move(old)[0], sql) == was != []
    if name == "users":
        assert sum(r[9] is not None and r[9] != r[1] for r in was) >= 2, "в наборе есть держатели — путать есть кого"


@pytest.mark.parametrize("named, kept", [(None, ""), ("Роутер", "Роутер"), ("Неизвестный пир у входа", "Неизвестный пир у входа")])
def test_only_a_stranger_without_a_name_of_his_own_loses_it(base420, edit, move, ask, named, kept):
    """Слова «Неизвестный пир» в 5.0.0 говорит показ, а имя, данное человеком, больше нигде не записано."""
    old = base420("users")
    edit(old, "UPDATE devices SET name = 'Неизвестный пир ' || address WHERE id IN (2, 3, 4)")
    edit(old, "UPDATE devices SET client_id = 1, private_key = NULL WHERE id = 2", "UPDATE devices SET client_id = 1 WHERE id = 3",
         "UPDATE devices SET private_key = NULL WHERE id = 4")
    if named:
        edit(old, f"UPDATE devices SET name = '{named}' WHERE id = 2")
    was = dict(ask(old, "SELECT id, name FROM devices"))
    now = dict(ask(move(old)[0], "SELECT id, name FROM devices"))
    assert was[2] and now == {**was, 2: kept}


def test_the_gateway_mark_comes_from_the_slots_for_both_records_of_a_pair(base420, edit, move, ask):
    old = base420("gateways")
    slots = [r[0] for r in ask(old, "SELECT device_id FROM gateways")]
    plain = [r[0] for r in ask(old, "SELECT id FROM devices") if r[0] not in slots]
    assert len(slots) == 2 and len(plain) >= 2
    edit(old, f"UPDATE devices SET twin_of = {slots[0]} WHERE id = {plain[0]}",
         f"UPDATE devices SET twin_of = {plain[0]}, is_gateway = 1 WHERE id = {plain[1]}")
    new, _ = move(old)
    assert {r[0] for r in ask(new, "SELECT id FROM devices WHERE is_gateway = 1")} == {*slots, plain[0]}
    assert ask(new, "SELECT COUNT(*) FROM devices WHERE is_gateway NOT IN (0, 1)") == [(0,)]


# ── 5.0.0 над перенесённой базой ────────────────────────────────────────────

@pytest.fixture
def world(tmp_path, monkeypatch):
    """Модуль идентичности 5.0.0, собранный над перенесённой базой."""
    def over(path):
        kit = importlib.import_module("tests5.kit.stand")             # имя `tests5.kit.stand` занято функцией
        monkeypatch.setattr(kit, "kernel_db", lambda _path, _defs=(): Kernel(path))
        return World(tmp_path)
    return over


def test_a_link_given_out_before_the_move_still_opens(base420, move, ask, world):
    old = base420("users")
    (code, target), = ask(old, "SELECT invite_code, id FROM clients WHERE id = 13")
    (given, device), = ask(old, "SELECT friend_code, device_id FROM device_friend")
    assert (purpose_of(code), purpose_of(given)) == ("profile", "holder")
    w = world(move(old)[0])
    assert w.claim(code, 700).target == target
    assert w.claim(given, 701).target == device


def test_the_second_admin_of_a_pair_has_no_rights_until_he_is_added(base420, move, ask, world):
    old = base420("pair_two_admins")
    assert ask(old, "SELECT peer_admin_id FROM reserve_peer") == [(424242,)]
    new, _ = move(old)
    assert ask(new, "SELECT COUNT(*) FROM identities WHERE subject = '424242'") == [(0,)]
    w = world(new)
    assert w.claim(w.admin_code("add"), 424242).change == "added"
    assert {b.subject for b in w.api.admin().bindings} == {str(ADMIN), "424242", "root"}
