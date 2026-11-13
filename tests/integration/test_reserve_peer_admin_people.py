"""Администратор второго сервера пары — человек, а не номер аккаунта.

- «тот же человек — администратор обоих серверов» решается по участнику: роль
  администратора второго сервера у участника с ролью администратора этого, даже когда
  основные аккаунты на двух серверах разные; аккаунт того сервера, которого здесь нет,
  слово пары не заводит — человек действует здесь своими аккаунтами этого сервера;
- аккаунты роли, открывшие этот бот, помнятся поштучно; уведомления роли (запрос
  аварийного кода, его итог, закрытие окна кода, тревога ничьей и её отбой, «кворум
  включён») идут им; запись прежнего вида (признак без перечня) — открывшей считается
  основная привязка;
- «сменился администратор» — когда сменился человек: другая основная привязка или из
  описателя ушли все, кто открыл бот; второй аккаунт того же человека добавлен или снят — тихо.

Цена ошибки: общий администратор с разными основными аккаунтами не видит раздела второго
сервера и не может ввести аварийный код, когда тот лежит; запрос кода уходит аккаунту, который
бот не открывал (Telegram его не доставит), а своему администратору сказано, что позвали;
добавленный у себя второй аккаунт гасит путь аварийного кода до нового /start и шлёт ложное
«сменился администратор».
"""
from __future__ import annotations

import types

import pytest

from awgbot.common.quorum import members as qm
from awgbot.proto import events as ev
from awgbot.util import pairproto
from tests import eventkit
from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm
from tests.integration._reserve_common import ADMIN, PEER_ADMIN

pytestmark = pytest.mark.integration
rsv = rc.rsv
SECOND = 7902                      # второй аккаунт администратора второго сервера
THERE = 7801                       # основной аккаунт общего администратора на втором сервере
HERE = 7905                        # второй аккаунт общего администратора на этом сервере


@pytest.fixture()
def paired(services, rsv):
    rc.pair_as_inviter(services, rsv)
    return services


def _st(services, **over) -> list:
    body = pairproto.check(pairproto.PAIR_PROTO, "st", rm.peer_st(**over), pairproto.INVITER)
    return services.reserve_st_in(body)


@pytest.fixture()
def shared(paired):
    """Один человек ведёт оба сервера: здесь основной — аккаунт установки, там — другой."""
    rc.own_admin(paired, int(ADMIN))
    _st(paired, admin=rc.desc(THERE, ADMIN))
    return paired


@pytest.fixture()
def two_accounts(paired):
    """Администратор второго сервера — другой человек с двумя аккаунтами."""
    _st(paired, admin=rc.desc(PEER_ADMIN, SECOND))
    return paired


def _open_window(services, since: str = "2026-11-12T10:00:00+03:00") -> list:
    return services.reserve_code_window_set(True, since=since, n=1, v=3, t=2)


def _code(services) -> dict:
    return dict(services.rsv_get("rsv_view").get("code") or {})


def _step_to(services, step, kind: str, variant: str | None = None) -> tuple[list, list[int]]:
    """Шаг и его события `kind` (варианта): сами события (вариант, роль, кнопки, срочность) и аккаунты,
    куда их доставил интерфейс; прочие события шага снимаются молча, выпущенное до шага — не его."""
    import asyncio
    from tests.conftest import FakeBot
    eventkit.take(services)
    out = step()
    assert not [a for a in out or [] if a and a[0] == "notify"], "и событием, и уведомлением"
    got = []
    for e in eventkit.queued(services):
        if e.kind == kind and (variant is None or e.variant == variant):
            got.append(e)
        else:
            eventkit.ack(services, e, "failed_other")
    bot = FakeBot()
    asyncio.run(eventkit.deliver(services, bot))
    return got, sorted(r[1] for r in bot.records if r[0] == "send_message")


# ── один человек на обоих серверах ───────────────────────────────────────────

def test_one_person_with_another_main_account_there_is_the_admin_here(shared):
    assert shared.rsv_get("rsv_peer_admin")["admin_id"] == THERE, "условие теста: там основной — другой аккаунт"
    assert shared.agent.identity.of_binding("telegram", str(THERE)) is None, "аккаунт от пары заведён здесь"
    assert shared.reserve_peer_admin_id() == ADMIN and THERE not in shared.admin_accounts()
    assert shared.reserve_self_peer_admin(), "общий администратор по участнику не узнан"
    assert not shared.reserve_is_peer_admin(THERE) and not shared.reserve_is_peer_admin(ADMIN)
    assert shared.reserve_code_sender_ok(ADMIN) and not shared.reserve_code_sender_ok(THERE)
    assert not shared.reserve_code_sender_ok(PEER_ADMIN)
    assert shared.reserve_peer_admin_summary()["self_admin"] is True
    assert shared.reserve_peer_admin_client() is None
    assert shared.reserve_peer_admin_targets() == [], "роли у него здесь нет — копий роли тоже"


def test_the_number_of_the_installation_is_still_the_same_person(paired):
    """Администратора в идентичности ещё нет, а вторая сторона назвала аккаунт установки."""
    _st(paired, admin=rc.desc(ADMIN))
    assert paired.reserve_self_peer_admin()


def test_another_person_is_not_the_admin_here(two_accounts):
    assert not two_accounts.reserve_self_peer_admin()
    assert two_accounts.reserve_is_peer_admin(PEER_ADMIN) and two_accounts.reserve_is_peer_admin(SECOND)


def test_the_code_request_of_one_person_comes_to_his_admin_chat_with_the_button(shared):
    got, to = _step_to(shared, lambda: _open_window(shared), ev.evt_reserveQuorum_code_needed)
    assert [(e.variant, e.role, e.actions, e.urgency) for e in got] == \
        [("at_reserve_same", "admin", ("do:enter_code",), "critical")] and to == [ADMIN], (got, to)
    assert _code(shared)["told"] is True
    shared.reserve_code_window_set(False, by="quorum")
    again, to = _step_to(shared, lambda: _open_window(shared), ev.evt_reserveQuorum_code_needed)
    assert [(e.role, e.actions, e.urgency) for e in again] == [("admin", ("do:enter_code",), "silent")] and to == [ADMIN], \
        "повтор эпизода ушёл не в его чат"


def test_the_window_closing_for_one_person_goes_to_his_admin_chat(shared):
    _open_window(shared)
    got, to = _step_to(shared, lambda: shared.reserve_code_window_set(False, by="link"),
                       ev.evt_reserveQuorum_code_window_closed)
    assert [e.role for e in got] == ["admin"] and to == [ADMIN], (got, to)


def test_the_code_is_taken_from_any_account_of_one_person_here(shared):
    rc.own_admin(shared, int(ADMIN), HERE)                  # второй аккаунт администратора этого сервера
    assert shared.reserve_self_peer_admin()
    _open_window(shared)
    for uid in (ADMIN, HERE):
        assert shared.reserve_code_in(uid, "DUMMY")["why"] == "garbled", uid   # дошло до разбора кода
    for uid in (THERE, PEER_ADMIN):
        assert shared.reserve_code_in(uid, "DUMMY")["why"] == "closed", uid


# ── кто открыл бот ───────────────────────────────────────────────────────────

def test_the_bot_opened_by_the_second_account_is_remembered_for_it(two_accounts):
    two_accounts.reserve_peer_admin_opened(SECOND)
    rec = two_accounts.rsv_get("rsv_peer_admin")
    assert rec["opened"] is True and rec["opened_by"] == [SECOND]
    assert two_accounts.reserve_peer_admin_targets() == [SECOND]
    assert two_accounts.reserve_st_body()["admin_opened"] is True


def test_an_account_outside_the_role_marks_nothing(two_accounts):
    two_accounts.reserve_peer_admin_opened(555)
    assert not two_accounts.rsv_get("rsv_peer_admin").get("opened")
    assert two_accounts.reserve_peer_admin_targets() == []


def test_the_main_account_goes_first(two_accounts):
    two_accounts.reserve_peer_admin_opened(SECOND)
    two_accounts.reserve_peer_admin_opened(PEER_ADMIN)
    two_accounts.reserve_peer_admin_opened(SECOND)
    assert two_accounts.reserve_peer_admin_targets() == [PEER_ADMIN, SECOND]


def test_a_record_of_the_prior_form_counts_the_main_binding_as_opened(two_accounts):
    rec = {k: v for k, v in two_accounts.rsv_get("rsv_peer_admin").items() if k != "opened_by"}
    two_accounts.rsv_put("rsv_peer_admin", {**rec, "opened": True})
    assert two_accounts.reserve_peer_admin_targets() == [PEER_ADMIN]


def test_the_code_request_goes_to_the_account_that_opened_the_bot(two_accounts):
    two_accounts.reserve_peer_admin_opened(SECOND)
    got, to = _step_to(two_accounts, lambda: _open_window(two_accounts), ev.evt_reserveQuorum_code_needed)
    assert [(e.variant, e.role) for e in got] == [("at_reserve", "admin"), ("at_primary", "peer_admin")], got
    assert to == sorted([ADMIN, SECOND]), to
    assert _code(two_accounts)["told"] is True


def test_nobody_opened_the_bot_nobody_is_called_and_the_admin_is_not_told_otherwise(two_accounts):
    got, to = _step_to(two_accounts, lambda: _open_window(two_accounts), ev.evt_reserveQuorum_code_needed)
    assert [(e.variant, e.role) for e in got] == [("at_reserve", "admin")] and to == [ADMIN], (got, to)
    assert got[0].fields["peer_told"] is False, got[0].fields
    assert _code(two_accounts)["told"] is False


def test_the_window_opened_again_calls_the_account_that_opened_the_bot_since(two_accounts):
    _open_window(two_accounts)
    two_accounts.reserve_code_window_set(False, by="quorum")
    two_accounts.reserve_peer_admin_opened(SECOND)
    got, to = _step_to(two_accounts, lambda: _open_window(two_accounts),   # тот же эпизод: теперь есть кому
                       ev.evt_reserveQuorum_code_needed, "at_primary")
    assert [(e.role, e.urgency) for e in got] == [("peer_admin", "critical")] and to == [SECOND], (got, to)


def test_the_window_closing_and_the_code_outcome_go_to_the_accounts_that_opened(two_accounts):
    two_accounts.reserve_peer_admin_opened(SECOND)
    _open_window(two_accounts)
    got, to = _step_to(two_accounts, lambda: two_accounts.reserve_code_window_set(False, by="seen"),
                       ev.evt_reserveQuorum_code_window_closed)
    assert [e.role for e in got] == ["peer_admin"] and to == [SECOND], (got, to)
    two_accounts.rsv_update("rsv_view", code={"pending": True, "open": False})
    got, to = _step_to(two_accounts, lambda: two_accounts.reserve_code_failed("ключ пакета не снялся"),
                       ev.evt_reserveQuorum_code_wrong)
    assert [e.role for e in got] == ["peer_admin"] and to == [SECOND], (got, to)


def test_the_code_outcome_without_anyone_who_opened_goes_to_the_main_binding(two_accounts):
    """Итог кода — как до перечня открывших: код ввели в чате роли, адресат есть всегда."""
    two_accounts.rsv_update("rsv_view", code={"pending": True, "open": False})
    got, to = _step_to(two_accounts, lambda: two_accounts.reserve_code_failed("процесс открытия отказал"),
                       ev.evt_reserveQuorum_code_open_failed)
    assert [e.role for e in got] == ["peer_admin"] and to == [PEER_ADMIN], (got, to)


def _tie(**over):
    base = {"l": "b", "tie_since": None, "see_nodes": lambda: [], "no_nodes": lambda: [], "votes": {}, "own": "see",
            "v": 2}
    return types.SimpleNamespace(**{**base, **over})


def test_the_tie_alarm_and_its_end_go_to_the_accounts_that_opened(two_accounts):
    two_accounts.reserve_peer_admin_opened(SECOND)
    got, to = _step_to(two_accounts, lambda: two_accounts.reserve_quorum_tie(_tie(), 0.0), ev.evt_reserveQuorum_tie,
                       "candidate")
    assert [e.role for e in got] == ["admin", "peer_admin"] and to == sorted([ADMIN, SECOND]), (got, to)
    got, to = _step_to(two_accounts, lambda: two_accounts.reserve_quorum_tie_over(_tie()), ev.evt_reserveQuorum_tie_over)
    assert [e.role for e in got] == ["admin", "peer_admin"] and to == sorted([ADMIN, SECOND]), (got, to)


def test_the_tie_alarm_of_one_person_is_one_message(shared):
    got, to = _step_to(shared, lambda: shared.reserve_quorum_tie(_tie(), 0.0), ev.evt_reserveQuorum_tie, "candidate")
    assert [e.role for e in got] == ["admin"] and to == [ADMIN], (got, to)
    got, to = _step_to(shared, lambda: shared.reserve_quorum_tie_over(_tie()), ev.evt_reserveQuorum_tie_over)
    assert [e.role for e in got] == ["admin"] and to == [ADMIN], (got, to)


def _enabled_to(services, line) -> tuple[list[str], list[int]]:
    """Роли адресатов события «голосование включено» и аккаунты, куда его доставил интерфейс."""
    import asyncio
    from tests.conftest import FakeBot
    eventkit.take(services)                               # выпущенное до шага — не его
    assert services._quorum_enabled_notes(line) == [], "и событием, и уведомлением"
    roles = [e.role for e in eventkit.queued(services, ev.evt_reserveQuorum_enabled)]
    bot = FakeBot()
    asyncio.run(eventkit.deliver(services, bot))
    return roles, sorted(r[1] for r in bot.records if r[0] == "send_message")


def test_quorum_enabled_goes_to_the_accounts_that_opened(two_accounts):
    line = qm.Members.make("a", 2, ["a", "b", "a1"])
    assert _enabled_to(two_accounts, line) == (["admin"], [ADMIN])
    two_accounts.reserve_peer_admin_opened(SECOND)
    assert _enabled_to(two_accounts, line) == (["admin", "peer_admin"], sorted([ADMIN, SECOND]))


def test_quorum_enabled_for_one_person_is_one_message(shared):
    line = qm.Members.make("a", 2, ["a", "b", "a1"])
    # одно событие администратору этого сервера, ни одного — роли второго; интерфейс шлёт его на все
    # аккаунты администратора ЭТОГО сервера (аккаунт того сервера слово пары здесь не заводит)
    rc.own_admin(shared, int(ADMIN), HERE)
    assert _enabled_to(shared, line) == (["admin"], sorted([ADMIN, HERE]))


# ── «сменился администратор» — когда сменился человек ────────────────────────

def _changed(services, **over) -> list[str]:
    """`st` второй стороны и кому этим шагом сказано «сменился администратор» — роли адресатов."""
    eventkit.take(services)                               # выпущенное до шага — не его
    _st(services, **over)
    return [e.role for e in eventkit.take(services) if e.kind == ev.evt_reservePair_admin_changed]


def test_a_second_account_added_is_quiet_and_the_bot_stays_opened(paired):
    paired.reserve_peer_admin_opened(PEER_ADMIN)
    assert _changed(paired, admin=rc.desc(PEER_ADMIN, SECOND)) == []
    rec = paired.rsv_get("rsv_peer_admin")
    assert rec["opened"] is True and rec["opened_by"] == [PEER_ADMIN] and rec["admin_id"] == PEER_ADMIN
    assert paired.reserve_peer_admin_targets() == [PEER_ADMIN], "путь аварийного кода погас после добавления аккаунта"


def test_a_second_account_dropped_is_quiet_and_its_opening_goes_with_it(two_accounts):
    two_accounts.reserve_peer_admin_opened(PEER_ADMIN)
    two_accounts.reserve_peer_admin_opened(SECOND)
    assert _changed(two_accounts, admin=rc.desc(PEER_ADMIN)) == []
    assert two_accounts.rsv_get("rsv_peer_admin")["opened_by"] == [PEER_ADMIN]
    assert two_accounts.reserve_peer_admin_targets() == [PEER_ADMIN]


def test_everyone_who_opened_the_bot_gone_from_the_descriptor_is_a_change(two_accounts):
    two_accounts.reserve_peer_admin_opened(SECOND)
    assert _changed(two_accounts, admin=rc.desc(PEER_ADMIN)) == ["admin"]
    assert not two_accounts.rsv_get("rsv_peer_admin")["opened"]
    assert two_accounts.reserve_peer_admin_targets() == []


def test_another_main_account_is_a_change(paired):
    paired.reserve_peer_admin_opened(PEER_ADMIN)
    assert _changed(paired, admin=rc.desc(7903, PEER_ADMIN)) == ["admin"]
    rec = paired.rsv_get("rsv_peer_admin")
    assert not rec["opened"] and rec["admin_id"] == 7903


def test_the_number_path_of_the_prior_form_still_resets_who_opened(paired):
    """Вторая сторона прежней формы называет другого номером: открывшие прежнего — не адресаты."""
    paired.reserve_peer_admin_opened(PEER_ADMIN)
    _st(paired, caps=[c for c in rc.compat.CAPS if c != "id1"], admin_id=7904)
    assert paired.reserve_peer_admin_id() == 7904 and paired.reserve_peer_admin_targets() == []
