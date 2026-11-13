"""Слова отказов устройств и конфигов у бота — те же байты, что у прежних обёрток.

Таблица на образцах: каждый код (операция, причина) из `bot/texts/refusals/{devices,configs}.py`
прогоняется через прежнюю обёртку (переименование, передача другу, перевыдача приглашения, выдача
конфига, удаление, перепривязка) — её слова и слова бота совпадают; строка через `error_text`
клиента агента — тоже.

Цена ошибки: человек, перешедший на экран над агентом, слышит не то, что слышал вчера, — или
«внутреннюю ошибку» вместо причины.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from awgbot.bot import errors
from awgbot.bot.agent.refusal import tag
from awgbot.bot.texts import refusals
from awgbot.bot.texts.refusals import configs as configs_words
from awgbot.bot.texts.refusals import devices as devices_words
from awgbot.domain.services.blocks import BlocksMixin
from awgbot.domain.services.devices import DevicesMixin
from awgbot.domain.services.types import ServiceError
from awgbot.proto.errors import ApiError, RemoteError

pytestmark = pytest.mark.unit


def _refusing(why: str) -> SimpleNamespace:
    def refuse(*_a, **_k):
        raise ApiError("failed", {"why": why, "via": VIA})
    module = SimpleNamespace(rename=refuse, handover=refuse, handover_regenerate=refuse, of_device=refuse,
                             of_gateway=refuse, add=refuse, remove=refuse, move=refuse)
    return SimpleNamespace(devices=module, configs=module)


class _Old(DevicesMixin):
    """Прежние обёртки над агентом, который отказывает кодом."""
    _TXT_GATEWAY_LOCKED = BlocksMixin._TXT_GATEWAY_LOCKED
    _refuse_if_gateway = BlocksMixin._refuse_if_gateway

    def __init__(self, why: str) -> None:
        self.agent = _refusing(why)
        dev = SimpleNamespace(id=1, name="x", client_id=1, is_gateway=False, friend_status=None, friend_tg_id=None,
                              holder_tg_id=None)
        self.db = SimpleNamespace(get_client=lambda cid: SimpleNamespace(id=cid, tg_id=None),
                                  get_device=lambda did: dev)


VIA = "DUMMY-host-says-no"          # что ответила служба хоста: хвост слов добавления устройства
_LEGACY = {
    "devices.add": lambda s: s.add_device(1, "x"),
    "devices.add_handover": lambda s: s.add_device(1, "x"),     # устройство для друга заводил тот же путь
    "devices.rename": lambda s: s.rename_device(1, "x"),
    "devices.handover": lambda s: s.make_device_friendly(1),
    "devices.handover_regenerate": lambda s: s.reissue_friend_code(1),
    "configs.of_device": lambda s: s.generate_config(1),
    "devices.remove": lambda s: s.remove_device(1),
    "devices.move": lambda s: s.reassign_device(1, 2),
}
ROWS = sorted({**devices_words.WORDS, **configs_words.WORDS})


@pytest.mark.parametrize("op, why", ROWS)
def test_the_words_of_the_bot_are_the_words_of_the_old_wrapper(op, why):
    with pytest.raises(ServiceError) as old:
        _LEGACY[op](_Old(why))
    said = refusals.said("failed", {"why": why, "via": VIA}, op)
    assert said is not None and said.text == str(old.value)
    refused = tag(RemoteError("failed", {"why": why, "via": VIA}, via="agent"), op)
    assert errors.error_text(refused) == str(old.value)


def test_the_shared_phrases_are_the_old_constants():
    from awgbot.agent.reserve.guest.guest import DEVICE_CONFIG_LATER
    assert devices_words.GATEWAY_LOCKED == BlocksMixin._TXT_GATEWAY_LOCKED
    assert configs_words.LATER == DEVICE_CONFIG_LATER


def test_both_areas_are_in_the_registry_and_each_code_has_one_area():
    keys = set(devices_words.WORDS) | set(configs_words.WORDS)
    assert keys <= set(refusals.WORDS)
    assert not set(devices_words.WORDS) & set(configs_words.WORDS)


@pytest.mark.parametrize("why", ["address_busy", "core"])
def test_the_add_refusal_names_what_the_host_service_answered_as_before(why):
    """Отказ добавления с ответом службы хоста (`via`) — тот же хвост, что у прежней обёртки."""
    class _Via(_Old):
        def __init__(self) -> None:
            super().__init__(why)

            def refuse(*_a, **_k):
                raise ApiError("failed", {"why": why, "via": "DUMMY-ANSWER"})
            self.agent = SimpleNamespace(devices=SimpleNamespace(add=refuse))
    with pytest.raises(ServiceError) as old:
        _Via().add_device(1, "x")
    refused = tag(RemoteError("failed", {"why": why, "via": "DUMMY-ANSWER"}, via="agent"), "devices.add")
    assert errors.error_text(refused) == str(old.value) and "DUMMY-ANSWER" in str(old.value)
