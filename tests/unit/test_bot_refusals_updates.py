"""Слова кнопок набора обновлений: код агента → те же слова, что говорил прежний путь.

Прежние слова — у их источников: всплывашки отказов хода (handlers/fleet до перевода —
таблица по коду), отказы пары серверов (тела резерва: пользователи у второго сервера, его
пользователи здесь, свой хвост, ожидание журнала — с действием «обновление»), отказы повтора
догона шлюза (кворум, ход идёт, повторять нечего), почему цель сейчас недоступна (своя установка) и
что перестанет работать в паре после обновления (модуль резерва). Здесь — по образцам: слова бота
совпадают с ними байт в байт. Текст продукта не цитируется.

Цена ошибки: администратор, нажавший «⬆️ Обновить», читает другую причину отказа, чем прежде, или
«внутренняя ошибка» вместо имени второго сервера; диалог предупреждает о паре не теми словами.
"""
from __future__ import annotations

import pytest

from awgbot.agent.reserve import model as rm
from awgbot.agent.reserve.journal.tail import C9_WAIT_REFUSED, OWN_TAIL_REFUSED
from awgbot.agent.reserve.move.away import AWAY_REFUSED, HOSTING_REFUSED
from awgbot.agent.reserve.pair import compat_after
from awgbot.agent.updates import model as um
from awgbot.bot import texts
from awgbot.bot.texts import fleet as ft
from awgbot.bot.texts import fleetwords, refusals
from awgbot.bot.texts.reserve import quorum as qt
from awgbot.domain.selfupdate.core import blocked_words

pytestmark = pytest.mark.unit

RUN_OPS = ("updates.fleet_start", "updates.fleet_retry")
# прежняя таблица всплывашек отказа хода по коду
PRIOR_RUN = {"running": ft.UPDATE_RUNNING_TOAST, "nothing": texts.UPDATE_NOTHING,
             "changed": texts.UPDATE_TARGET_CHANGED_TOAST, "links": ft.UPDATE_LINKS_BUSY_TOAST}


def _said(op: str, why: str, **data: object) -> str:
    found = refusals.said("failed", {"why": why, **data}, op)
    assert found is not None and not found.markup, (op, why)
    return found.text


@pytest.mark.parametrize("op", RUN_OPS)
@pytest.mark.parametrize("why", sorted(PRIOR_RUN))
def test_the_run_refusals_are_the_former_toasts(op, why):
    assert _said(op, why) == PRIOR_RUN[why]


@pytest.mark.parametrize("op", RUN_OPS)
def test_the_pair_refusals_are_the_words_of_the_reserve(op):
    assert _said(op, "reserve_away", peer="Beta") == AWAY_REFUSED.format(name="Beta")
    assert _said(op, "reserve_hosting", peer="Beta") == HOSTING_REFUSED.format(name="Beta")
    assert (_said(op, "reserve_waiting", wait="tail", peer="Beta")
            == OWN_TAIL_REFUSED.format(name="Beta", what="обновление"))
    assert (_said(op, "reserve_waiting", wait="journal", peer="Beta")
            == C9_WAIT_REFUSED.format(name="Beta", what="обновление"))


def test_the_gateway_retry_refusals_are_the_former_toasts():
    assert _said("updates.fleet_gw_retry", "fenced") == qt.ADMIN_FENCED
    assert _said("updates.fleet_gw_retry", "running") == ft.UPDATE_RUNNING_TOAST
    assert _said("updates.fleet_gw_retry", "nothing") == refusals.updates.GW_RETRY_NOTHING


def test_codes_the_former_path_did_not_word_have_no_words():
    assert refusals.said("failed", {"why": "changed"}, "updates.fleet_gw_retry") is None


def test_the_guest_instance_refusal_is_the_words_of_its_fence():
    """Набор на гостевом экземпляре закрыт: те же слова, что у загородки гостя (прежде — отказ тела
    из перечня хостовых)."""
    assert refusals.said("failed", {"why": "guest"}, "updates.fleet_start") == refusals.Said(
        refusals.common.GUEST_WORDS)


def test_why_the_target_is_blocked_is_the_former_sentence():
    b = um.Blocked(why="migration_generation", tag="v5.1.0", generation=2, release_generation=3)
    assert fleetwords.blocked(b) == blocked_words(b)


def _shift(**kw: object) -> rm.AfterVersion:
    base = {"out": False, "inn": False, "line": False, "back": False, "peer": "Beta", "version": "5.1.0",
            "floor": "5.0.0", "peer_version": "5.0.0", "peer_floor": "5.0.0"}
    return rm.AfterVersion(**{**base, **kw})  # type: ignore[arg-type]


def _prior(a: rm.AfterVersion) -> str:
    return compat_after.text({"out": a.out, "in": a.inn, "line": a.line, "back": a.back, "name": a.peer,
                              "version": a.version, "floor": a.floor, "peer_version": a.peer_version,
                              "peer_floor": a.peer_floor})


@pytest.mark.parametrize("a", [
    _shift(out=True), _shift(inn=True), _shift(inn=True, back=True), _shift(out=True, inn=True, line=True),
    _shift(out=True, inn=True, line=True, version="5.0.0", peer_version="5.1.0"), _shift(inn=True, peer=""),
], ids=["out", "in", "in-back", "line-peer-behind", "line-here-behind", "no-name"])
def test_what_stops_working_in_the_pair_is_the_former_warning(a):
    assert fleetwords.pair_after(a) == _prior(a)
