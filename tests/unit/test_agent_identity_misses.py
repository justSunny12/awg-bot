"""Модуль идентичности агента: счёт неверных кодов администратора.

Цена ошибки: предела нет или он в памяти клиента — код из двенадцати букв
перебирают, перезапуская бота; счёт общий или по коду — посторонний пятью
словами запирает администратора, и доступ к установке не вернуть до конца окна;
отказ за пределом, ставший записью, — запертый не выйдет, пока пишет; счёт,
откатившийся вместе с отказом кода, — предела нет вовсе; верный код, не
сбросивший счёт, — администратор запирается своими же давними опечатками.
"""
from __future__ import annotations

import json

import pytest

from awgbot.agent.identity import misses
from awgbot.agent.identity.model import ADMIN_CODE_S, ADMIN_MISS_MAX, ADMIN_MISS_WINDOW_S, CODE_BODY
from awgbot.agent.identity.ops import Identity
from awgbot.agent.identity.store import MISSES
from awgbot.agent.kernel import state
from awgbot.agent.kernel.clock import Clock
from awgbot.proto.errors import ApiError
from tests.identstand import Stand, tg

pytestmark = pytest.mark.unit

WRONG = "A" + "y" * CODE_BODY
ME, OTHER = "telegram:100", "telegram:200"


@pytest.fixture
def stand(tmp_path):
    s = Stand(tmp_path / "k.db")
    yield s
    s.close()


def _refusal(ident: Identity, code: str) -> tuple[str, object]:
    with pytest.raises(ApiError) as e:
        ident.claim(code)
    return e.value.name, e.value.data.get("why")


def _miss(stand: Stand, times: int = 1, code: str = WRONG) -> None:
    for _ in range(times):
        assert _refusal(stand.ident, code) == ("failed", "code_unknown")


def _counted(stand: Stand) -> dict[str, int]:
    raw = state.get(stand.kernel.conn(), MISSES)
    return {actor: len(seen) for actor, seen in json.loads(raw).items()} if raw else {}


# ── предел ───────────────────────────────────────────────────────────────────

def test_the_limit_is_five_in_ten_minutes_as_it_was_in_the_bot():
    assert (ADMIN_MISS_MAX, ADMIN_MISS_WINDOW_S) == (5, 600)


def test_wrong_codes_up_to_the_limit_are_checked_and_the_next_one_is_refused_unchecked(stand):
    _miss(stand, ADMIN_MISS_MAX)
    assert _refusal(stand.ident, WRONG) == ("denied", "too_many")
    assert _counted(stand) == {ME: ADMIN_MISS_MAX}, "отказ за пределом стал записью счёта"


def test_beyond_the_limit_the_right_code_is_refused_too_and_stays_alive(stand):
    code = stand.ident.admin_code("first").code
    _miss(stand, ADMIN_MISS_MAX)
    before = stand.dump()
    assert _refusal(stand.ident, code) == ("denied", "too_many")
    assert stand.dump() == before, "за пределом код сверен или погашен"
    stand.as_actor(OTHER)
    assert stand.ident.claim(code).purpose == "admin"


def test_a_refusal_beyond_the_limit_does_not_extend_the_lock(stand):
    _miss(stand, ADMIN_MISS_MAX)
    stand.tick(ADMIN_MISS_WINDOW_S - 1)
    assert _refusal(stand.ident, WRONG) == ("denied", "too_many")
    stand.tick(1)                                  # окно первых записей вышло, попытка за пределом его не сдвинула
    assert _refusal(stand.ident, WRONG) == ("failed", "code_unknown")


def test_the_window_slides_by_the_moment_of_each_wrong_code(stand):
    _miss(stand)
    stand.tick(60)
    _miss(stand, ADMIN_MISS_MAX - 1)
    assert _refusal(stand.ident, WRONG) == ("denied", "too_many")
    stand.tick(ADMIN_MISS_WINDOW_S - 61)
    assert _refusal(stand.ident, WRONG) == ("denied", "too_many"), "запись сочтена старой на секунду раньше окна"
    stand.tick(1)                                                    # первой записи ровно окно — она больше не в счёт
    _miss(stand)
    assert _refusal(stand.ident, WRONG) == ("denied", "too_many")
    assert _counted(stand) == {ME: ADMIN_MISS_MAX}, "вышедшая из окна запись не убрана"


@pytest.mark.parametrize("how", ["expired", "admin_exists", "no_admin", "bound_elsewhere"])
def test_every_refusal_of_an_admin_code_is_a_wrong_code(stand, how):
    if how == "expired":
        code = stand.ident.admin_code("first").code
        stand.tick(ADMIN_CODE_S + 1)
        want = "code_expired"
    elif how == "admin_exists":
        stand.ident.admin_put([tg(1)])
        code = WRONG.replace("y", "b")
        stand.plant_admin_code(code, "first")
        want = "admin_exists"
    elif how == "no_admin":
        code = WRONG.replace("y", "c")
        stand.plant_admin_code(code, "add")
        want = "no_admin"
    else:
        stand.user(100)
        stand.ident.admin_put([tg(1)])
        code = stand.ident.admin_code("add").code
        want = "bound_elsewhere"
    assert _refusal(stand.ident, code) == ("failed", want)
    assert _counted(stand) == {ME: 1}


def test_the_count_survives_the_refusal_that_rolled_the_claim_back(stand):
    """Отказ кода откатывает транзакцию предъявления — счёт пишется своей."""
    stand.user(100)
    stand.ident.admin_put([tg(1)])
    code = stand.ident.admin_code("add").code
    for _ in range(ADMIN_MISS_MAX):
        assert _refusal(stand.ident, code) == ("failed", "bound_elsewhere")
    assert _refusal(stand.ident, code) == ("denied", "too_many")
    assert stand.as_actor(OTHER).ident.claim(code).purpose == "admin", "отказы погасили живой код"


# ── по актору ────────────────────────────────────────────────────────────────

def test_a_strangers_wrong_codes_do_not_lock_the_admin_out(stand):
    code = stand.ident.admin_code("first").code
    stand.as_actor(OTHER)
    _miss(stand, ADMIN_MISS_MAX)
    assert _refusal(stand.ident, code) == ("denied", "too_many")
    stand.as_actor(ME)
    assert stand.ident.claim(code).purpose == "admin", "чужие неверные коды заперли администратора"
    assert _counted(stand) == {OTHER: ADMIN_MISS_MAX}


def test_each_actor_has_its_own_five(stand):
    for actor in (ME, OTHER, "telegram:300"):
        stand.as_actor(actor)
        _miss(stand, ADMIN_MISS_MAX - 1)
    for actor in (ME, OTHER, "telegram:300"):
        stand.as_actor(actor)
        _miss(stand)
        assert _refusal(stand.ident, WRONG) == ("denied", "too_many")


def test_the_count_is_by_the_actor_not_by_the_code(stand):
    for letter in "bcdef"[:ADMIN_MISS_MAX]:
        _miss(stand, code="A" + letter * CODE_BODY)
    assert _refusal(stand.ident, "A" + "z" * CODE_BODY) == ("denied", "too_many")


@pytest.mark.parametrize("actor", ["cli:root", "apikey:k7f2a9c1", None])
def test_the_terminal_and_a_key_cannot_present_a_code_and_are_not_counted(stand, actor):
    """Кода из терминала или ключом не предъявить вовсе — считать нечего, и предел так не обойти."""
    code = stand.ident.admin_code("first").code
    stand.as_actor(actor)
    for _ in range(ADMIN_MISS_MAX + 1):
        assert _refusal(stand.ident, code) == ("denied", "not_telegram")
    assert _counted(stand) == {}
    assert stand.as_actor(ME).ident.claim(code).purpose == "admin"


# ── что не считается ─────────────────────────────────────────────────────────

def test_codes_with_a_target_are_not_counted_and_not_limited(stand):
    for _ in range(ADMIN_MISS_MAX + 1):
        assert _refusal(stand.ident, "C" + "y" * CODE_BODY) == ("failed", "code_unknown")
    assert _counted(stand) == {}
    _miss(stand, ADMIN_MISS_MAX)
    code = stand.ident.code_issue("profile", 7).code
    assert stand.ident.claim(code).target == 7, "предел кодов администратора закрыл приглашение"


def test_a_text_that_is_no_code_is_not_counted(stand):
    for _ in range(ADMIN_MISS_MAX + 1):
        assert _refusal(stand.ident, "привет-привет") == ("failed", "code_unknown")
    assert _counted(stand) == {}


def test_a_write_refused_because_the_peer_writes_this_base_is_not_a_wrong_code(tmp_path):
    """Отказ записи при следовании приходит не отказом договора: код жив — и не посчитан."""
    class Away(RuntimeError):
        pass

    def refused_write(_claimed):
        raise Away("решения пишет второй сервер")
    s = Stand(tmp_path / "away.db")
    try:
        ident = Identity(s.kernel, clock=Clock(now=lambda: s.at), actor=lambda: s.actor,
                         completes={"admin": refused_write},
                         refused=lambda e: "Beta" if isinstance(e, Away) else None)
        s.ident.admin_put([tg(1)])
        code = s.ident.admin_code("add").code
        for _ in range(ADMIN_MISS_MAX + 1):
            with pytest.raises(ApiError) as e:
                ident.claim(code)
            assert (e.value.name, e.value.data) == ("failed", {"why": "reserve_away", "peer": "Beta"})
        assert _counted(s) == {}
    finally:
        s.close()


def test_a_completer_that_says_the_peer_writes_this_base_is_not_a_wrong_code_either(tmp_path):
    def away(_claimed):
        raise ApiError("failed", {"why": "reserve_away", "peer": "Beta"})
    s = Stand(tmp_path / "away.db")
    try:
        ident = Identity(s.kernel, clock=Clock(now=lambda: s.at), actor=lambda: s.actor, completes={"admin": away})
        code = s.ident.admin_code("first").code
        for _ in range(ADMIN_MISS_MAX + 1):
            assert _refusal(ident, code) == ("failed", "reserve_away")
        assert _counted(s) == {}
    finally:
        s.close()


# ── верный код ───────────────────────────────────────────────────────────────

def test_the_right_code_starts_the_count_of_the_actor_anew(stand):
    _miss(stand, ADMIN_MISS_MAX - 1)
    stand.as_actor(OTHER)
    _miss(stand, 2)
    stand.as_actor(ME)
    assert stand.ident.claim(stand.ident.admin_code("first").code).purpose == "admin"
    assert _counted(stand) == {OTHER: 2}, "сброшен не тот счёт"
    _miss(stand, ADMIN_MISS_MAX)                                      # снова целых пять, а не одна оставшаяся
    assert _refusal(stand.ident, WRONG) == ("denied", "too_many")


def test_a_code_with_a_target_does_not_reset_the_count(stand):
    _miss(stand, ADMIN_MISS_MAX - 1)
    stand.ident.claim(stand.ident.code_issue("profile", 7).code)
    assert _counted(stand) == {ME: ADMIN_MISS_MAX - 1}


# ── хранилище ────────────────────────────────────────────────────────────────

def test_the_count_survives_a_restart_and_is_shared_by_every_client(stand):
    """Новый экземпляр модуля над той же базой — перезапуск агента или бота, второй клиент."""
    _miss(stand, ADMIN_MISS_MAX - 1)
    again = Identity(stand.kernel, clock=Clock(now=lambda: stand.at), actor=lambda: stand.actor, completes={})
    assert _refusal(again, WRONG) == ("failed", "code_unknown")
    assert _refusal(again, WRONG) == ("denied", "too_many")
    assert _refusal(stand.ident, WRONG) == ("denied", "too_many")


def test_old_records_of_everyone_leave_with_the_next_record(stand):
    stand.as_actor(OTHER)
    _miss(stand, 3)
    stand.tick(ADMIN_MISS_WINDOW_S)
    stand.as_actor(ME)
    _miss(stand)
    assert _counted(stand) == {ME: 1}, "записи старше окна остались лежать"


def test_the_last_record_gone_leaves_no_key_at_all(stand):
    _miss(stand)
    assert state.has(stand.kernel.conn(), MISSES)
    stand.ident.claim(stand.ident.admin_code("first").code)
    assert not state.has(stand.kernel.conn(), MISSES)


def test_a_right_code_without_a_count_writes_nothing(stand):
    code = stand.ident.admin_code("first").code
    before = stand.kernel.commits
    stand.ident.claim(code)
    assert stand.kernel.commits == before + 1, "сброс пустого счёта стоил коммита"
    assert not state.has(stand.kernel.conn(), MISSES)


@pytest.mark.parametrize("raw", ["", "не json", "[1, 2]", '{"telegram:100": "x"}', '{"telegram:100": ["не момент"]}'])
def test_an_unreadable_count_reads_as_empty_and_does_not_break_the_claim(stand, raw):
    with stand.kernel.tx():
        state.put(stand.kernel.conn(), MISSES, raw)
    _miss(stand)
    assert _counted(stand) == {ME: 1}


def test_the_count_is_a_counter_write_not_a_data_change(stand):
    kinds: list[str] = []
    stand.kernel.on_commit(kinds.append)
    _miss(stand)
    assert kinds == ["counters"], "запись счёта объявила смену данных установки"


def test_a_count_that_cannot_be_written_leaves_the_refusal_of_the_code_as_it_is(stand, monkeypatch):
    def broken(_self, _seen):
        raise RuntimeError("DUMMY")
    monkeypatch.setattr(type(stand.ident._store), "misses_put", broken)
    assert _refusal(stand.ident, WRONG) == ("failed", "code_unknown")


def test_the_check_beyond_the_limit_writes_nothing(stand):
    _miss(stand, ADMIN_MISS_MAX)
    before = stand.kernel.commits
    with pytest.raises(ApiError):
        misses.check(stand.ident._store, Clock(now=lambda: stand.at), ME)
    assert _refusal(stand.ident, WRONG) == ("denied", "too_many")
    assert stand.kernel.commits == before
