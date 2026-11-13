"""Слова отказа «предел устройства выше предела профиля» — те же, что у прежних экранов предела.

Прежние экраны (шаг лимита устройства у пользователя и администратора, `handlers/devcore.py`)
сверяли предел сами и говорили `texts.device_limit_over(предел профиля)`; теперь отказывает агент
кодом `over_profile` с пределом профиля в данных — бот говорит те же байты: и всплывашкой, и
строкой сообщения.

Цена ошибки: администратор, у которого профиль понизили между экраном и нажатием, слышит
«внутреннюю ошибку» вместо «не больше N — лимита профиля».
"""
from __future__ import annotations

import pytest

from awgbot.agent.traffic.model import OVER_PROFILE
from awgbot.bot import errors, texts
from awgbot.bot.agent.refusal import tag
from awgbot.bot.texts import refusals
from awgbot.bot.texts.refusals import traffic as traffic_words
from awgbot.proto.errors import RemoteError

pytestmark = pytest.mark.unit

GB = 1 << 30


# предел ставит и правка предела устройства, и устройство для передачи (оно заводится вместе с пределом)
OPS = ("traffic.limit_device_put", "devices.add_handover")


@pytest.mark.parametrize("op", OPS)
@pytest.mark.parametrize("limit", [GB, 50 * GB, 1536 * GB])
def test_the_words_are_the_old_screen_words(limit, op):
    said = refusals.said("failed", {"why": OVER_PROFILE, "limit": limit}, op)
    assert said is not None and said.text == texts.device_limit_over(limit)
    refused = tag(RemoteError("failed", {"why": OVER_PROFILE, "limit": limit}, via="agent"), op)
    assert errors.spoken(refused)
    assert errors.error_text(refused) == texts.device_limit_over(limit)
    assert errors.error_line(refused) == texts.device_limit_over(limit), "строка сообщения пометила ⚠️ второй раз"


def test_the_area_is_in_the_registry():
    assert set(traffic_words.WORDS) <= set(refusals.WORDS)
    assert set(traffic_words.WORDS) == {(op, OVER_PROFILE) for op in OPS}
