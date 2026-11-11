"""Модуль идентичности агента: ключи API.

Цена ошибки: секрет в базе открытым — копия базы даёт доступ к агенту; разные
отказы на «нет ключа» и «не тот секрет» — по ответу перебираются номера
ключей; отозванный ключ, который ещё сверяется, — отобранный доступ работает
дальше; запись «использован» на каждой сверке — каждый привет сессии
становится писателем базы.
"""
from __future__ import annotations

import re

import pytest

from awgbot.agent.identity import codes
from awgbot.agent.identity.model import KeyOwner
from awgbot.proto.errors import ApiError
from tests.identstand import Stand, sha

pytestmark = pytest.mark.unit

KEY_FORM = re.compile(r"awg_([a-z0-9]{8})_([A-Za-z0-9_-]{43})")


@pytest.fixture
def stand(tmp_path):
    s = Stand(tmp_path / "k.db")
    yield s
    s.close()


@pytest.fixture
def pid(stand):
    return stand.user(700)


def _denied(stand: Stand, text: str) -> ApiError:
    with pytest.raises(ApiError) as e:
        stand.ident.apikey_verify(text)
    return e.value


def test_a_key_is_awg_id_secret_and_only_the_hash_of_the_secret_is_kept(stand, pid):
    issued = stand.ident.apikey_issue(pid)
    found = KEY_FORM.fullmatch(issued.key)
    assert found is not None and found.group(1) == issued.id
    secret = found.group(2)
    assert stand.rows("SELECT id, sha256, created_at, last_used_at, revoked_at FROM api_keys") == [
        (issued.id, sha(secret), stand.moment(), None, None)]
    assert secret not in repr(stand.dump())
    assert ("apikey", issued.id) in [(b.provider, b.subject) for b in stand.ident.get(pid).bindings]
    assert stand.ident.of_binding("apikey", issued.id).id == pid


def test_a_key_for_nobody_is_refused(stand):
    with pytest.raises(ApiError) as e:
        stand.ident.apikey_issue(42)
    assert (e.value.name, e.value.data) == ("failed", {"why": "no_participant"})
    assert stand.count("api_keys") == 0 and stand.count("identities") == 0


def test_a_taken_id_is_not_issued_again(stand, pid, monkeypatch):
    first = stand.ident.apikey_issue(pid).id
    queue = [first, first, "zz000000"]
    monkeypatch.setattr(codes, "new_key_id", lambda: queue.pop(0))
    assert stand.ident.apikey_issue(pid).id == "zz000000" and not queue


def test_verify_names_the_actor_and_the_participant(stand, pid):
    issued = stand.ident.apikey_issue(pid)
    stand.tick(5)
    assert stand.ident.apikey_verify(issued.key) == KeyOwner(actor=f"apikey:{issued.id}", participant=pid)
    assert stand.rows("SELECT last_used_at FROM api_keys") == [(stand.moment(),)]


def test_the_use_mark_is_written_at_most_once_a_minute(stand, pid):
    key = stand.ident.apikey_issue(pid).key
    stand.ident.apikey_verify(key)
    first = stand.moment()
    commits = stand.kernel.commits
    stand.tick(30)
    stand.ident.apikey_verify(key)
    stand.tick(29)
    stand.ident.apikey_verify(key)
    assert stand.kernel.commits == commits                              # сверка без записи — без коммита
    assert stand.rows("SELECT last_used_at FROM api_keys") == [(first,)]
    stand.tick(1)
    stand.ident.apikey_verify(key)
    assert stand.kernel.commits == commits + 1
    assert stand.rows("SELECT last_used_at FROM api_keys") == [(stand.moment(),)]


def test_every_failure_is_the_same_denial(stand, pid):
    issued = stand.ident.apikey_issue(pid)
    other = stand.ident.apikey_issue(pid)
    secret = KEY_FORM.fullmatch(issued.key).group(2)
    foreign = KEY_FORM.fullmatch(other.key).group(2)
    texts = [
        f"awg_{issued.id}_{foreign}",                                 # чужой секрет к верному id
        f"awg_{issued.id}_{secret[:-1]}A" if secret[-1] != "A" else f"awg_{issued.id}_{secret[:-1]}B",
        f"awg_zzzzzzzz_{secret}",                                     # нет такого ключа
        f"awg_{issued.id.upper()}_{secret}", f"awg_{issued.id}_{secret}=", f"awk_{issued.id}_{secret}",
        f"awg_{issued.id}{secret}", "awg_" + "a" * 12, "x" * 128, "",
    ]
    errors = [_denied(stand, t) for t in texts]
    assert {(e.name, tuple(e.data.items())) for e in errors} == {("denied", (("why", "key_unknown"),))}
    stand.ident.apikey_revoke(issued.id)
    e = _denied(stand, issued.key)
    assert (e.name, e.data) == ("denied", {"why": "key_unknown"})
    assert stand.rows("SELECT last_used_at FROM api_keys") == [(None,), (None,)]


def test_revoke_drops_the_binding_and_keeps_the_record(stand, pid):
    issued = stand.ident.apikey_issue(pid)
    stand.tick(10)
    assert stand.ident.apikey_revoke(issued.id) is True
    assert stand.ident.apikey_revoke(issued.id) is False
    assert stand.ident.apikey_revoke("nokey000") is False
    assert stand.rows("SELECT id, revoked_at FROM api_keys") == [(issued.id, stand.moment())]
    assert stand.ident.of_binding("apikey", issued.id) is None
    assert [b.provider for b in stand.ident.get(pid).bindings] == ["telegram"]
    assert stand.ident.label_put("apikey", issued.id, "x", "x") is False
    [k] = stand.ident.apikey_list()
    assert (k.id, k.participant, k.revoked_at) == (issued.id, pid, stand.moment())


def test_list_is_every_key_newest_first(stand, pid):
    a = stand.ident.apikey_issue(pid).id
    stand.tick(10)
    b = stand.ident.apikey_issue(pid).id
    c = stand.ident.apikey_issue(pid).id                               # та же секунда — позже выпущенный выше
    stand.ident.apikey_revoke(b)
    stand.tick(70)
    stand.ident.apikey_verify(stand.ident.apikey_issue(pid).key)
    listed = stand.ident.apikey_list()
    assert [k.id for k in listed][1:] == [c, b, a]
    assert [k.revoked_at is not None for k in listed] == [False, False, True, False]
    assert listed[0].last_used_at == stand.moment() and listed[-1].last_used_at is None
