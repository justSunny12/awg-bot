"""Счёт неверных кодов администратора: пять за десять минут на аккаунт, у сервера, переживает перезапуск.

Цена ошибки: код администратора подбирают перебором (счёта нет, он у клиента и обнуляется переподключением
или перезапуском); посторонний, перебирая коды, запирает настоящего администратора; отказ «следование» или
код приглашения засчитываются как попытка подбора; запертый продлевает себе замок каждой попыткой.
"""
from __future__ import annotations

import pytest

from awgbot.agent.identity.model import ADMIN_MISS_MAX, ADMIN_MISS_WINDOW_S
from awgbot.agent.kernel.errors import WriteHeld
from awgbot.proto.errors import ApiError

from ._make import rebuild, tg

WRONG = ["A" + f"wrong{i:02d}xxxx"[:11] for i in range(20)]       # коды администратора по форме, которых нет


def _try(w, code, who=500, api=None):
    """Предъявить код; ответ — причина отказа или «ok»."""
    w.st.act_as(f"telegram:{who}" if isinstance(who, int) else who)
    try:
        (api or w.api).claim(code, "", "")
    except ApiError as e:
        return e.data.get("why")
    finally:
        w.st.act_as(None)
    return "ok"


def _miss(w, n, who=500, start=0):
    for i in range(n):
        assert _try(w, WRONG[start + i], who) == "code_unknown", f"попытка {i + 1} не сверена"


def test_wrong_codes_up_to_the_limit_are_checked_and_the_next_one_is_refused_unchecked(w):
    _miss(w, ADMIN_MISS_MAX)
    assert _try(w, WRONG[10]) == "too_many"


def test_beyond_the_limit_the_right_code_is_refused_too_and_stays_alive(w):
    right = w.api.admin_code("first").code
    _miss(w, ADMIN_MISS_MAX)
    assert _try(w, right) == "too_many"
    assert w.api.admin() is None, "за пределом верный код всё же назначил администратора"
    w.st.clock.shift(seconds=ADMIN_MISS_WINDOW_S + 1)
    assert _try(w, right) == "ok", "верный код погас, пока аккаунт был заперт"


def test_a_refusal_beyond_the_limit_does_not_extend_the_lock(w):
    _miss(w, ADMIN_MISS_MAX)
    w.st.clock.shift(seconds=ADMIN_MISS_WINDOW_S - 60)
    assert _try(w, WRONG[10]) == "too_many"
    w.st.clock.shift(seconds=61)
    assert _try(w, WRONG[11]) == "code_unknown", "отказ за пределом записан как неверный код и продлил замок"


def test_the_window_slides_by_the_moment_of_each_wrong_code(w):
    for i in range(ADMIN_MISS_MAX):
        assert _try(w, WRONG[i]) == "code_unknown"
        w.st.clock.shift(seconds=60)
    assert _try(w, WRONG[9]) == "too_many"
    w.st.clock.shift(seconds=ADMIN_MISS_WINDOW_S - 5 * 60 + 1)            # первая ушла из окна
    assert _try(w, WRONG[10]) == "code_unknown"
    assert _try(w, WRONG[11]) == "too_many"


@pytest.mark.parametrize("how", ["expired", "admin_exists", "bound_elsewhere"])
def test_every_refusal_of_an_admin_code_counts(w, how):
    """Не только «кода нет»: просроченный, «администратор уже есть», «аккаунт у другого» — тоже попытка."""
    if how == "bound_elsewhere":
        w.user(500)
    code = w.api.admin_code("first").code
    if how == "expired":
        w.st.clock.shift(seconds=86400 + 1)
    if how == "admin_exists":
        w.appoint([tg(1)])
    assert _try(w, code) == {"expired": "code_expired"}.get(how, how)
    _miss(w, ADMIN_MISS_MAX - 1)
    assert _try(w, WRONG[15]) == "too_many", f"отказ {how} не засчитан неверным кодом"


def test_a_strangers_wrong_codes_do_not_lock_the_admin_out(w):
    right = w.api.admin_code("first").code
    _miss(w, ADMIN_MISS_MAX, who=666)
    assert _try(w, WRONG[10], who=666) == "too_many"
    assert _try(w, right, who=500) == "ok"


def test_each_account_has_its_own_count(w):
    _miss(w, ADMIN_MISS_MAX - 1, who=501)
    _miss(w, ADMIN_MISS_MAX - 1, who=502)
    assert _try(w, WRONG[10], who=501) == "code_unknown"
    assert _try(w, WRONG[11], who=502) == "code_unknown"
    assert _try(w, WRONG[12], who=501) == "too_many"


def test_the_right_code_starts_the_count_anew(w):
    _miss(w, ADMIN_MISS_MAX - 1)
    assert _try(w, w.api.admin_code("first").code) == "ok"
    _miss(w, ADMIN_MISS_MAX - 1, start=5)
    assert _try(w, WRONG[15]) == "code_unknown", "принятый код не сбросил счёт"
    assert _try(w, WRONG[16]) == "too_many"


def test_codes_with_a_target_are_not_counted_and_not_limited(w):
    for i in range(ADMIN_MISS_MAX + 2):
        assert _try(w, "C" + f"nope{i:02d}xxxxx"[:11]) == "code_unknown"
        assert _try(w, "F" + f"nope{i:02d}xxxxx"[:11]) == "code_unknown"
    _miss(w, ADMIN_MISS_MAX - 1)
    assert _try(w, WRONG[10]) == "code_unknown", "неверные коды приглашения засчитаны к кодам администратора"


def test_a_code_with_a_target_does_not_reset_the_count(w):
    _miss(w, ADMIN_MISS_MAX - 1)
    assert _try(w, w.api.code_issue("profile", 7).code) == "ok"
    assert _try(w, WRONG[10]) == "code_unknown"
    assert _try(w, WRONG[11]) == "too_many"


@pytest.mark.parametrize("actor", ["cli:root", "adapter:telegram"])
def test_who_cannot_present_a_code_is_not_counted(w, actor):
    for i in range(ADMIN_MISS_MAX + 1):
        assert _try(w, WRONG[i], who=actor) == "not_telegram"


def test_the_count_lives_at_the_server_and_survives_a_restart(w):
    """Счёт — у агента в базе, а не у клиента: новый процесс модуля над той же базой помнит неверные коды."""
    _miss(w, ADMIN_MISS_MAX)
    again = rebuild(w.st, w.ports)
    assert _try(w, WRONG[10], api=again.api) == "too_many", "перезапуск обнулил счёт неверных кодов"


def test_a_write_held_by_the_peer_is_not_a_wrong_code(w):
    """Решения базы пишет другой процесс: отказ ядра — не неверный код, счёт его не видит. Отказ ядра
    приходит из записи соседа в транзакции предъявления — здесь из `access.changed`."""
    w.appoint([tg(1)])
    code = w.api.admin_code("replace").code
    _miss(w, ADMIN_MISS_MAX - 1)
    w.ports.access.reset("changed").raises("changed", WriteHeld("решения пишет другой процесс"))
    w.st.act_as("telegram:500")
    with pytest.raises(WriteHeld):
        w.api.claim(code, "", "")
    w.st.act_as(None)
    w.ports.access.reset("changed").answer("changed", None)
    assert _try(w, WRONG[10]) == "code_unknown", "отказ записи под следованием засчитан неверным кодом"
    assert _try(w, WRONG[11]) == "too_many"
