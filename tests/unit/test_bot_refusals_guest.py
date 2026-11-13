"""Операция, закрытая гостевому экземпляру (`failed{why: guest}`), — слова его загородки у любой операции.

Что гостевому экземпляру закрыто, решает агент: операции, которые действуют на хост, отказывают кодом
`guest` (маршрутизация, слоты, копии, обновления и набор, переезд профилей). Бот перечня этих операций не
держит — общий код говорит те же слова, что всплывашка загородки гостя и прежний отказ тела из перечня
хостовых; область со своими словами на эту причину говорит их.

Цена ошибки: закрытое действие на резерве отвечает «внутренней ошибкой» — администратор не понимает,
что оно вернётся вместе с пользователями, и повторяет его; или слова разошлись с загородкой, и одно и то
же «недоступно» звучит на резерве по-разному.
"""
from __future__ import annotations

import pytest

from awgbot.agent.reserve.guest import guest as rsv_guest
from awgbot.bot.texts import refusals
from awgbot.bot.texts.refusals import migration
from awgbot.bot.texts.reserve import guest as gt

pytestmark = pytest.mark.unit

# операции разных модулей, которые гостевому экземпляру отказывают кодом `guest`
CLOSED = ("routing.provision", "routing.lists_refresh", "slots.remove", "slots.rekey", "slots.join_issue",
          "slots.smb_tunnel_put", "backups.make", "updates.fleet_start", "updates.fleet_gw_retry",
          "migration.prepare", "migration.start")


def test_the_words_are_the_words_of_the_fence_and_of_the_former_refusal():
    assert refusals.common.GUEST_WORDS == gt.UNAVAILABLE == rsv_guest.GUEST_REFUSED == migration.GUEST


@pytest.mark.parametrize("op", CLOSED)
def test_every_operation_closed_to_the_guest_says_the_fence_words(op):
    assert refusals.said("failed", {"why": "guest"}, op) == refusals.Said(gt.UNAVAILABLE)


def test_an_area_with_its_own_words_for_the_guest_keeps_them(monkeypatch):
    monkeypatch.setitem(refusals.WORDS, ("slots.remove", "guest"), "DUMMY своё")
    assert refusals.said("failed", {"why": "guest"}, "slots.remove") == refusals.Said("DUMMY своё")


def test_only_a_failed_operation_is_the_guest_refusal():
    assert refusals.said("denied", {"why": "guest"}, "slots.remove") is None
    assert refusals.said("invalid", {"why": "guest"}, "slots.remove") is None
