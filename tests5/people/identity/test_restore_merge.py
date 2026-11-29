"""Шаг слияния восстанавливаемой копии у идентичности: администратор после копии с другой линии — текущий.

Цена ошибки: после восстановления чужой копии администратор этого сервера теряет чат и терминал, а
`cli:root` и действующий код администратора достаются участнику чужого сервера.
"""
from __future__ import annotations

import pytest

from tests5.fixtures.restore420 import scenarios as S
from tests5.service.backups import _corpus as C

ADMIN_OF = ("clients", "participant_roles")


def _admins(path):
    return C.rows(path, ("participant_roles",), "SELECT participant_id FROM participant_roles WHERE role = 'admin'")


def _bound(path, provider, subject):
    got = C.rows(path, ("identities",), "SELECT participant_id FROM identities WHERE provider = ? AND subject = ?",
                 (provider, subject))
    return got[0][0] if got else None


def test_the_live_admin_absent_from_a_foreign_copy_is_made_with_his_bindings_and_alone_in_the_role(tmp_path):
    got = C.merge(tmp_path, S.by_name("clean_admin_not_in_copy"))
    (pid,), = _admins(got.result)
    assert _bound(got.result, "telegram", str(S.ADMIN)) == pid
    assert _bound(got.result, "cli", "root") == pid, "терминал остался за администратором копии"
    assert _bound(got.result, "telegram", str(S.OTHER_ADMIN)) not in (None, pid), "привязку копии унесло"
    assert got.m.ids.pairs("participant", "live", born=True) == [(1, pid)]


def test_the_live_admin_found_in_the_copy_keeps_its_participant(tmp_path):
    got = C.merge(tmp_path, S.by_name("foreign_same"))
    (pid,), = _admins(got.result)
    with_copy = C.rows(got.copy, ("identities",), "SELECT participant_id FROM identities WHERE subject = ?",
                       (str(S.ADMIN),))
    assert pid == with_copy[0][0]
    assert got.m.ids.pairs("participant", "live", born=False) == [(1, pid)]


def test_the_admin_codes_are_the_live_ones_and_the_other_codes_those_of_the_copy(tmp_path):
    def codes(copy, live):
        C.write(copy, "INSERT INTO claims (code_sha256, purpose, mode, expires_at, created_by, created_at) "
                "VALUES ('copy-admin', 'admin', 'first', ?, 'cli:root', ?)", (S.NOW, S.COPY_AT))
        C.write(live, "INSERT INTO claims (code_sha256, purpose, mode, expires_at, created_by, created_at) "
                "VALUES ('live-admin', 'admin', 'add', ?, 'cli:root', ?)", (S.NOW, S.AFTER))
    got = C.merge(tmp_path, S.by_name("foreign_same"), before=codes)
    claims = C.rows(got.result, ("claims",), "SELECT code_sha256, purpose, mode FROM claims ORDER BY purpose")
    assert ("live-admin", "admin", "add") in claims
    assert all(c[0] != "copy-admin" for c in claims), "код администратора копии остался действующим"
    assert (C.sha("DUMMYINVITE1"), "profile", "") in claims, "приглашение копии пропало"


def test_without_a_live_admin_the_admin_of_the_copy_stays(tmp_path):
    got = C.merge(tmp_path, S.by_name("clean_no_live_admin"))
    (pid,), = _admins(got.result)
    assert _bound(got.result, "telegram", str(S.ADMIN)) == pid
    assert got.m.ids.pairs("participant", "live") == []


def test_on_the_same_line_and_without_the_live_base_the_identities_are_untouched(tmp_path):
    for name in ("same_same", "unreadable_same"):
        got = C.merge(tmp_path / name, S.by_name(name))
        base = got.copy if name.startswith("unreadable") else tmp_path / name / "live.db"
        q = "SELECT participant_id, provider, subject FROM identities ORDER BY id"
        assert C.rows(got.result, ("identities",), q) == C.rows(base, ("identities",), q), name
        assert got.m.ids.pairs("participant", "live") == []


def test_a_second_admin_role_in_the_copy_is_taken_off(tmp_path):
    """Роль у прочих снимается: в копии роль могла быть у участника, который теперь не администратор."""
    def second(copy, _live):                                   # в копии роль и у Ивана
        C.write(copy, "INSERT INTO participant_roles (participant_id, role) SELECT participant_id, 'admin' "
                "FROM identities WHERE subject = '2001'")
    got = C.merge(tmp_path, S.by_name("foreign_same"), before=second)
    (pid,), = _admins(got.result)
    assert pid == _bound(got.result, "telegram", str(S.ADMIN))


def _participants(path):
    return C.rows(path, ("participants",), "SELECT COUNT(*) FROM participants")[0][0]


def _install_admin(pid):
    """Живой администратор — участник установки после первого устройства: роль и терминал, чата нет."""
    def setup(_copy, live):
        C.write(live, "UPDATE clients SET participant_id = NULL WHERE id = 2")
        C.write(live, "DELETE FROM participants WHERE id IN (SELECT participant_id FROM identities "
                "WHERE subject = ?)", (str(S.ADMIN),))
        C.write(live, "INSERT INTO participants (id, name, created_at) VALUES (?, '', ?)", (pid, S.NOW))
        C.write(live, "INSERT INTO participant_roles (participant_id, role) VALUES (?, 'admin')", (pid,))
        C.write(live, "INSERT INTO identities (participant_id, provider, subject, created_at) "
                "VALUES (?, 'cli', 'root', ?)", (pid, S.NOW))
        C.write(live, "UPDATE clients SET participant_id = ? WHERE id = 2", (pid,))
    return setup


def test_a_live_admin_without_a_chat_leaves_the_role_to_the_admin_of_the_copy_and_gives_him_the_terminal(tmp_path):
    def setup(copy, live):
        _install_admin(50)(copy, live)
        C.write(copy, "UPDATE identities SET participant_id = (SELECT participant_id FROM identities WHERE "
                "subject = '2001') WHERE provider = 'cli'")
    got = C.merge(tmp_path, S.by_name("foreign_same"), before=setup)
    keep = _bound(got.copy, "telegram", str(S.ADMIN))
    assert _admins(got.result) == [(keep,)]
    assert _bound(got.result, "cli", "root") == keep
    assert _participants(got.result) == _participants(got.copy), "заведён лишний участник"
    assert got.m.ids.pairs("participant", "live", born=False) == [(50, keep)]


def test_without_the_live_base_the_admin_of_the_copy_takes_the_terminal_and_his_codes_are_gone(tmp_path):
    def setup(copy, _live):
        C.write(copy, "UPDATE identities SET participant_id = (SELECT participant_id FROM identities WHERE "
                "subject = '2001') WHERE provider = 'cli'")
        C.write(copy, "INSERT INTO claims (code_sha256, purpose, mode, expires_at, created_by, created_at) "
                "VALUES ('copy-admin', 'admin', 'add', ?, 'cli:root', ?)", (S.NOW, S.COPY_AT))
    got = C.merge(tmp_path, S.by_name("unreadable_same"), before=setup)
    keep = _bound(got.copy, "telegram", str(S.ADMIN))
    assert _admins(got.result) == [(keep,)]
    assert _bound(got.result, "cli", "root") == keep
    assert C.rows(got.result, ("claims",), "SELECT COUNT(*) FROM claims WHERE purpose = 'admin'") == [(0,)]
    assert (C.sha("DUMMYINVITE1"),) in C.rows(got.result, ("claims",), "SELECT code_sha256 FROM claims")


def test_without_the_live_base_a_missing_terminal_is_bound_to_the_admin_of_the_copy(tmp_path):
    got = C.merge(tmp_path, S.by_name("unreadable_same"),
                  before=lambda copy, _live: C.write(copy, "DELETE FROM identities WHERE provider = 'cli'"))
    assert _bound(got.result, "cli", "root") == _bound(got.copy, "telegram", str(S.ADMIN))


def test_the_chat_of_the_live_admin_held_by_a_user_of_the_copy_makes_him_the_admin_with_his_own_profile(tmp_path):
    """Как ADMIN_ID 4.2.0: профиль с Telegram установки — профиль администратора; профиль остаётся его."""
    got = C.merge(tmp_path, S.by_name("clean_admin_is_user_in_copy"))
    ivan = _bound(got.copy, "telegram", str(S.ADMIN))
    other = _bound(got.copy, "telegram", str(S.OTHER_ADMIN))
    assert ivan != other
    assert _admins(got.result) == [(ivan,)], "роль осталась у администратора копии"
    assert _bound(got.result, "telegram", str(S.ADMIN)) == ivan
    assert _bound(got.result, "telegram", str(S.OTHER_ADMIN)) == other, "привязку копии унесло"
    assert _bound(got.result, "cli", "root") == ivan
    assert _participants(got.result) == _participants(got.copy), "заведён лишний участник"
    assert C.rows(got.result, ("clients",), "SELECT id FROM clients WHERE participant_id = ?", (ivan,)) == [(3,)]
    assert C.rows(got.result, ("devices",), "SELECT client_id FROM devices WHERE public_key = ?",
                  (S.key(11),)) == [(3,)], "устройство шлюза — не у профиля администратора результата"
    assert got.m.ids.pairs("participant", "live", born=False) == [(1, ivan)]


def test_a_second_chat_of_the_live_admin_held_by_another_user_stays_with_him(tmp_path):
    """Привязка, чей участник держит свой профиль, к администратору результата не переходит."""
    def second(_copy, live):
        C.write(live, "INSERT INTO identities (participant_id, provider, subject, created_at) SELECT participant_id, "
                "'telegram', '2002', ? FROM identities WHERE subject = ?", (S.NOW, str(S.ADMIN)))
    got = C.merge(tmp_path, S.by_name("clean_admin_is_user_in_copy"), before=second)
    ivan = _bound(got.copy, "telegram", str(S.ADMIN))
    olga = _bound(got.copy, "telegram", "2002")
    assert _admins(got.result) == [(ivan,)]
    assert _bound(got.result, "telegram", "2002") == olga, "у человека отняли его профиль"


@pytest.mark.parametrize("pid, chat", [(0, "5555"), (99, str(S.ADMIN))])
def test_of_several_live_admins_the_one_with_the_least_number_is_taken(tmp_path, pid, chat):
    def setup(_copy, live):
        C.write(live, "INSERT INTO participants (id, name, created_at) VALUES (?, '', ?)", (pid, S.NOW))
        C.write(live, "INSERT INTO participant_roles (participant_id, role) VALUES (?, 'admin')", (pid,))
        C.write(live, "INSERT INTO identities (participant_id, provider, subject, created_at) "
                "VALUES (?, 'telegram', '5555', ?)", (pid, S.NOW))
    got = C.merge(tmp_path, S.by_name("foreign_restored"), before=setup)
    (admin,), = _admins(got.result)
    assert _bound(got.result, "telegram", chat) == admin
