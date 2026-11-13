"""Слова отказов модуля профилей у бота — те же байты, что у прежней обёртки нового приглашения.

Таблица на образцах: каждый код (операция, причина) из `bot/texts/refusals/users.py` прогоняется через
прежнюю обёртку (`regenerate_invite`) над агентом, который отказывает этим кодом, — её слова и слова бота
совпадают; строка через `error_text` клиента агента — тоже. Причина без слов у бота — наверх, как у
прежней обёртки.

Цена ошибки: администратор, перешедший на экран над агентом, слышит не то, что слышал вчера, — или
«внутреннюю ошибку» вместо «приглашение уже предъявлено».
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from awgbot.bot import errors
from awgbot.bot.agent.refusal import tag
from awgbot.bot.texts import refusals
from awgbot.bot.texts.refusals import users as users_words
from awgbot.domain.services.clients import ClientsMixin
from awgbot.domain.services.types import ServiceError
from awgbot.proto.errors import ApiError, RemoteError

pytestmark = pytest.mark.unit


class _Old(ClientsMixin):
    """Прежняя обёртка над агентом, который отказывает кодом."""

    def __init__(self, why: str) -> None:
        def refuse(*_a, **_k):
            raise ApiError("failed", {"why": why})
        self.agent = SimpleNamespace(users=SimpleNamespace(invite=refuse))


@pytest.mark.parametrize("op, why", sorted(k for k in users_words.WORDS if k[0] == "users.invite"))
def test_the_words_of_the_bot_are_the_words_of_the_old_wrapper(op, why):
    with pytest.raises(ServiceError) as old:
        _Old(why).regenerate_invite(7)
    said = refusals.said("failed", {"why": why}, op)
    assert said is not None and said.text == str(old.value) and not said.markup
    refused = tag(RemoteError("failed", {"why": why}, via="agent"), op)
    assert errors.error_text(refused) == str(old.value) and errors.spoken(refused)


def test_a_reason_without_words_goes_up_as_with_the_old_wrapper():
    with pytest.raises(ApiError):
        _Old("other").regenerate_invite(7)
    refused = tag(RemoteError("failed", {"why": "other"}, via="agent"), "users.invite")
    assert not errors.spoken(refused)


def test_the_area_is_in_the_registry_and_shares_no_code_with_others():
    from awgbot.bot.texts.refusals import configs, devices
    assert set(users_words.WORDS) <= set(refusals.WORDS)
    assert not set(users_words.WORDS) & (set(devices.WORDS) | set(configs.WORDS))
