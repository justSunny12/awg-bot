"""Слова отказов переезда профилей: код агента → те же слова, что говорил прежний слой.

Прежние слова — у их источников: отказ резерва и гостевого экземпляра (агент), занятый рычаг,
второй интерфейс не настроен, резолвер не запустился, причина «переезд затеян сменой ядра» (тело
переезда). Здесь — по образцам: слова реестра совпадают с ними байт в байт.

Цена ошибки: администратор, нажавший «Начать переезд», читает в записи итога другую причину,
чем прежде, или «внутренняя ошибка» вместо имени резерва, у которого сейчас пользователи.
"""
from __future__ import annotations

import pytest

from awgbot.agent.migration._common import LEVER, ServiceErrorMigration
from awgbot.agent.migration.model import BUSY
from awgbot.agent.reserve.guest import guest as rsv_guest
from awgbot.agent.reserve.move import away as rsv_away
from awgbot.bot.texts import refusals
from awgbot.bot.texts.refusals import migration as words

pytestmark = pytest.mark.unit

LEVER_OPS = ("migration.start", "migration.cancel", "migration.finish")


def _said(op: str, why: str, **data: object) -> str:
    found = refusals.said("failed", {"why": why, **data}, op)
    assert found is not None and not found.markup, (op, why)
    return found.text


@pytest.mark.parametrize("op", LEVER_OPS)
def test_the_guest_and_the_reserve_say_their_former_words(op):
    assert _said(op, "guest") == rsv_guest.GUEST_REFUSED
    assert _said(op, "reserve_away", peer="Beta") == rsv_away.AWAY_REFUSED.format(name="Beta")
    assert _said(op, "reserve_hosting", peer="Beta") == rsv_away.HOSTING_REFUSED.format(name="Beta")


@pytest.mark.parametrize("op", LEVER_OPS)
def test_a_busy_lever_says_what_is_going_on(op):
    with LEVER("завершается"):
        with pytest.raises(ServiceErrorMigration) as e:
            with LEVER("запускается"):
                pass
    assert e.value.why == BUSY
    assert _said(op, "busy", **e.value.data) == str(e.value)


def test_the_start_refusals_say_the_body_words():
    assert _said("migration.start", "not_prepared") == "Переезд не настроен: не заполнены ключи в app.yaml"
    assert (_said("migration.start", "resolver", detail="dnsmasq не стартовал")
            == "резолвер пользователей на новом интерфейсе не запущен: dnsmasq не стартовал")


def test_the_kernel_driven_migration_is_named_like_the_body_reason():
    from types import SimpleNamespace
    from awgbot.agent.migration import _state
    gen = SimpleNamespace(target=lambda: 3, applied=lambda: 2)
    hooks = SimpleNamespace(running=lambda: True, available=lambda: True)
    m = SimpleNamespace(p=SimpleNamespace(generation=gen, hooks=hooks))
    assert _said("migration.cancel", "blocked", blocked="generation", generation=3) == _state.blocked_reason(m)


def test_finish_after_the_migration_ended_says_the_screen_is_stale():
    assert _said("migration.finish", "not_running") == words.NOT_RUNNING


def test_unknown_reasons_have_no_words():
    assert refusals.said("failed", {"why": "conflict"}, "migration.start") is None


def test_the_guest_instance_refusal_of_any_operation_is_the_words_of_its_fence():
    """Подготовка переезда своих слов у области не имеет; гостевому экземпляру она закрыта — слова его
    загородки, как прежде у отказа тела из перечня хостовых."""
    assert refusals.said("failed", {"why": "guest"}, "migration.prepare").text == rsv_guest.GUEST_REFUSED
