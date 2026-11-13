"""Слова отказов действий профилей у бота — те же байты, что у прежних обёрток: продление и правка дат
(модуль подписок), блокировка устройства в слоте шлюза (модуль блокировок), вид периода при создании
профиля (модуль профилей).

Таблица на образцах: каждый код из файлов слов прогоняется через прежнюю обёртку над агентом, который
отказывает этим кодом, — её слова и слова бота совпадают; строка через `error_text` клиента агента — тоже.
Удаление профиля администратора агент отказывает теми словами, которыми бот отказывал сам.

Цена ошибки: администратор, перешедший на экран над агентом, слышит не то, что слышал вчера, — или
«внутреннюю ошибку» вместо понятной причины.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from awgbot.bot import errors
from awgbot.bot.agent.refusal import tag
from awgbot.bot.texts import refusals
from awgbot.bot.texts.refusals import blocks as block_words
from awgbot.bot.texts.refusals import subscription as sub_words
from awgbot.bot.texts.refusals import users as users_words
from awgbot.domain.services.blocks import BlocksMixin
from awgbot.domain.services.clients import ClientsMixin
from awgbot.domain.services.subscription.period import PeriodMixin
from awgbot.domain.services.types import ServiceError
from awgbot.proto.errors import ApiError, RemoteError

pytestmark = pytest.mark.unit

KIND = "month"


def _refuse(why: str, **data):
    def run(*_a, **_k):
        raise ApiError("failed", {"why": why, **data})
    return run


class _Period(PeriodMixin):
    def __init__(self, why: str) -> None:
        self.agent = SimpleNamespace(subscription=SimpleNamespace(extend=_refuse(why), dates_put=_refuse(why)))


class _Blocks(BlocksMixin):
    def __init__(self, why: str) -> None:
        self.agent = SimpleNamespace(blocks=SimpleNamespace(device_block=_refuse(why)))


class _Clients(ClientsMixin):
    def __init__(self, why: str) -> None:
        self.agent = SimpleNamespace(users=SimpleNamespace(create=_refuse(why, kind=KIND)))


def _old(op: str, why: str) -> str:
    """Слова прежней обёртки на отказ операции `op` кодом `why`."""
    import datetime
    calls = {
        "subscription.extend": lambda: _Period(why).extend_period(7, KIND, True),
        "subscription.dates_put": lambda: _Period(why).set_subscription_dates(
            7, datetime.datetime(2026, 1, 1, tzinfo=datetime.timezone.utc), None),
        "blocks.device_block": lambda: _Blocks(why).block_device_manual(7, 16, True),
        "users.create": lambda: _Clients(why).create_client("Ф", 2, KIND),
    }
    with pytest.raises(ServiceError) as e:
        calls[op]()
    return str(e.value)


WORDED = sorted(set(sub_words.WORDS) | set(block_words.WORDS) | {("users.create", "kind")})


@pytest.mark.parametrize("op, why", WORDED)
def test_the_words_of_the_bot_are_the_words_of_the_old_wrapper(op, why):
    data = {"why": why, "kind": KIND}
    said = refusals.said("failed", data, op)
    assert said is not None and not said.markup and said.text == _old(op, why)
    refused = tag(RemoteError("failed", data, via="agent"), op)
    assert errors.error_text(refused) == said.text and errors.spoken(refused)


def test_the_admin_profile_removal_is_refused_in_the_words_the_bot_used():
    said = refusals.said("failed", {"why": "service"}, "users.remove")
    assert said is not None and said.text == users_words.ADMIN_UNDELETABLE


def test_the_areas_are_in_the_registry():
    assert set(sub_words.WORDS) | set(block_words.WORDS) <= set(refusals.WORDS)
    assert {("users.create", "kind"), ("users.remove", "service")} <= set(refusals.WORDS)
