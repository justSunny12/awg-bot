"""Модуль идентичности агента: коды с целью (приглашение профиля, передача
устройства) и их предъявление.

Цена ошибки: открытый код в базе — копия базы раздаёт доступ ко всем
ожидающим профилям; перевыпуск, не погасивший прежний, — потерянная ссылка
продолжает открывать профиль; отказ достройщика, после которого остался
участник или привязка, — человек без профиля навсегда «уже с доступом»;
предъявление из терминала или ключом — их привязка у чужого профиля; мусор,
ушедший запросом в базу, — перебор кодов стоит базе работы.
"""
from __future__ import annotations

import sqlite3

import pytest

from awgbot.agent.identity import codes
from awgbot.agent.identity.model import CODE_ALPHABET, CODE_BODY, HAS_ACCESS, Claimed
from awgbot.proto.errors import ApiError
from tests.identstand import Stand, sha

pytestmark = pytest.mark.unit


@pytest.fixture
def stand(tmp_path):
    s = Stand(tmp_path / "k.db")
    yield s
    s.close()


def _why(e: pytest.ExceptionInfo[ApiError]) -> tuple[str, object]:
    return e.value.name, e.value.data.get("why")


# ── выпуск ───────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("purpose, letter", [("profile", "C"), ("holder", "F")])
def test_a_code_is_the_purpose_letter_and_a_body_of_the_alphabet_and_only_its_hash_is_kept(stand, purpose, letter):
    stand.actor = "cli:root"
    issued = stand.ident.code_issue(purpose, 7)
    code = issued.code
    assert issued.expires_at is None
    assert code[0] == letter and len(code) == 1 + CODE_BODY and set(code[1:]) <= set(CODE_ALPHABET)
    assert stand.rows("SELECT code_sha256, purpose, target_id, mode, expires_at, created_by FROM claims") == [
        (sha(code), purpose, 7, "", None, "cli:root")]
    dumped = repr(stand.dump())
    assert code not in dumped and code[1:] not in dumped
    assert stand.ident.code_live(purpose, 7) and not stand.ident.code_live(purpose, 8)


def test_an_actor_outside_a_call_issues_with_an_empty_author(stand):
    stand.actor = None
    stand.ident.code_issue("profile", 7)
    assert stand.rows("SELECT created_by FROM claims") == [("",)]


def test_reissue_kills_the_previous_code_of_the_target(stand):
    old = stand.ident.code_issue("profile", 7).code
    new = stand.ident.code_issue("profile", 7).code
    assert old != new and stand.count("claims") == 1
    with pytest.raises(ApiError) as e:
        stand.ident.claim(old)
    assert _why(e) == ("failed", "code_unknown")
    assert stand.ident.claim(new).target == 7


def test_codes_of_different_purposes_for_the_same_number_live_apart(stand):
    stand.ident.code_issue("profile", 7)
    stand.ident.code_issue("holder", 7)
    assert stand.ident.code_live("profile", 7) and stand.ident.code_live("holder", 7)
    assert stand.ident.code_drop("holder", 7) is True
    assert stand.ident.code_live("profile", 7) and not stand.ident.code_live("holder", 7)
    assert stand.ident.code_drop("holder", 7) is False


def test_a_hash_equal_to_a_live_code_is_not_issued_twice(stand, monkeypatch):
    first = stand.ident.code_issue("profile", 1).code
    queue = [first, first, "C" + "b" * CODE_BODY]
    monkeypatch.setattr(codes, "new_code", lambda purpose: queue.pop(0))
    again = stand.ident.code_issue("profile", 2).code
    assert again == "C" + "b" * CODE_BODY and not queue
    assert stand.ident.code_live("profile", 1) and stand.ident.code_live("profile", 2)


# ── перенос кода на двойника ─────────────────────────────────────────────────

def test_retarget_moves_the_live_code_and_the_code_of_the_target_dies(stand):
    moving = stand.ident.code_issue("holder", 10).code
    busy = stand.ident.code_issue("holder", 11).code
    assert stand.ident.code_retarget("holder", 10, 11) is True
    assert not stand.ident.code_live("holder", 10) and stand.ident.code_live("holder", 11)
    with pytest.raises(ApiError) as e:
        stand.ident.claim(busy)
    assert _why(e) == ("failed", "code_unknown")
    assert stand.ident.claim(moving).target == 11


def test_retarget_without_a_live_code_says_false_and_touches_nothing(stand):
    stand.ident.code_issue("holder", 11)
    before = stand.dump()
    assert stand.ident.code_retarget("holder", 10, 11) is False
    assert stand.ident.code_retarget("profile", 11, 12) is False
    assert stand.dump() == before


def test_retarget_onto_itself_keeps_the_code(stand):
    code = stand.ident.code_issue("holder", 10).code
    assert stand.ident.code_retarget("holder", 10, 10) is True
    assert stand.ident.claim(code).target == 10


# ── предъявление ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("purpose", ["profile", "holder"])
def test_a_claim_from_a_new_account_makes_the_participant_with_an_empty_binding(stand, purpose):
    code = stand.ident.code_issue(purpose, 7).code
    stand.actor = "telegram:555"
    got = stand.ident.claim(code)
    assert got == Claimed(purpose=purpose, participant=got.participant, fresh=True, target=7, dropped=[])
    assert stand.seen == [got]
    who = stand.ident.of_binding("telegram", "555")
    assert who is not None and who.id == got.participant and who.roles == [] and who.name == ""
    [b] = who.bindings
    assert (b.provider, b.subject, b.label, b.handle, b.seen_at) == ("telegram", "555", "", "", None)
    assert b.created_at == stand.moment()
    assert not stand.ident.code_live(purpose, 7) and stand.count("claims") == 0


def test_a_claim_from_a_known_account_takes_its_participant(stand):
    pid = stand.user(555, target=1)
    code = stand.ident.code_issue("holder", 9).code
    stand.actor = "telegram:555"
    got = stand.ident.claim(code)
    assert (got.participant, got.fresh, got.purpose) == (pid, False, "holder")
    assert stand.count("participants") == 1 and stand.count("identities") == 1


def test_a_used_code_does_not_open_twice(stand):
    code = stand.ident.code_issue("profile", 7).code
    stand.ident.claim(code)
    before = stand.dump()
    stand.actor = "telegram:777"
    with pytest.raises(ApiError) as e:
        stand.ident.claim(code)
    assert _why(e) == ("failed", "code_unknown")
    assert stand.dump() == before


@pytest.mark.parametrize("why", [HAS_ACCESS, "target_gone"])
def test_a_refusal_of_the_completer_rolls_back_participant_binding_and_its_work_and_the_code_lives(stand, why):
    code = stand.ident.code_issue("profile", 7).code
    before = stand.dump()
    stand.refuse["profile"] = ApiError("failed", {"why": why})
    stand.actor = "telegram:555"
    with pytest.raises(ApiError) as e:
        stand.ident.claim(code)
    assert _why(e) == ("failed", why)
    assert len(stand.seen) == 1 and stand.seen[0].fresh            # достройщик звали — и его отметка ушла с откатом
    assert stand.dump() == before
    assert stand.ident.code_live("profile", 7)
    del stand.refuse["profile"]
    assert stand.ident.claim(code).fresh is True                    # код живой, и тот же человек проходит


def test_a_completer_failing_unexpectedly_rolls_back_too(stand):
    code = stand.ident.code_issue("holder", 7).code
    before = stand.dump()
    stand.refuse["holder"] = ApiError("internal")
    with pytest.raises(ApiError):
        stand.ident.claim(code)
    assert stand.dump() == before


def test_a_purpose_without_a_completer_is_target_gone_and_nothing_remains(tmp_path):
    s = Stand(tmp_path / "k.db", purposes=("profile",))
    try:
        code = s.ident.code_issue("holder", 7).code
        before = s.dump()
        with pytest.raises(ApiError) as e:
            s.ident.claim(code)
        assert _why(e) == ("failed", "target_gone")
        assert s.dump() == before and s.ident.code_live("holder", 7)
    finally:
        s.close()


@pytest.mark.parametrize("actor", ["cli:root", "apikey:abcd1234", None, "telegram:", "guest:beta", "system:x"])
def test_only_telegram_presents_a_code(stand, actor):
    code = stand.ident.code_issue("profile", 7).code
    before = stand.dump()
    stand.actor = actor
    for text in (code, "мусор"):                                     # отказ актору — раньше разбора кода
        with pytest.raises(ApiError) as e:
            stand.ident.claim(text)
        assert _why(e) == ("denied", "not_telegram")
    assert stand.dump() == before


@pytest.mark.parametrize("text", [
    "C" + "a" * (CODE_BODY - 1), "C" + "a" * (CODE_BODY + 1), "X" + "a" * CODE_BODY, "c" + "a" * CODE_BODY,
    "C" + "-" * CODE_BODY, "C" + "ж" * CODE_BODY, "C" + "a" * (CODE_BODY - 1) + " ", "",
])
def test_text_not_in_code_form_is_code_unknown_without_asking_the_base(stand, text):
    stand.ident.code_issue("profile", 7)
    seen: list[str] = []
    stand.kernel.conn().set_trace_callback(seen.append)
    try:
        with pytest.raises(ApiError) as e:
            stand.ident.claim(text)
        assert seen == []
        with pytest.raises(ApiError):
            stand.ident.claim("C" + "a" * CODE_BODY)                   # по форме — уже запрос: слежка видит
        assert any("claims" in s for s in seen)
    finally:
        stand.kernel.conn().set_trace_callback(None)
    assert _why(e) == ("failed", "code_unknown")


def test_a_well_formed_unknown_code_and_a_code_with_a_changed_letter_are_unknown(stand):
    code = stand.ident.code_issue("profile", 7).code
    for text in ("C" + "a" * CODE_BODY, "F" + code[1:], "A" + code[1:]):
        with pytest.raises(ApiError) as e:
            stand.ident.claim(text)
        assert _why(e) == ("failed", "code_unknown")
    assert stand.ident.code_live("profile", 7)


def test_after_a_refused_write_lock_the_thread_commits_as_before(stand):
    """Чужой писатель держит замок: действие отказывает, а следующее — коммитит."""
    other = sqlite3.connect(stand.kernel.path)
    other.execute("BEGIN IMMEDIATE")
    try:
        with pytest.raises(sqlite3.OperationalError):
            stand.ident.code_issue("profile", 7)
    finally:
        other.rollback()
        other.close()
    code = stand.ident.code_issue("profile", 7).code
    assert stand.rows("SELECT code_sha256 FROM claims") == [(sha(code),)]
    stand.ident.claim(code)
    assert stand.count("participants") == 1
