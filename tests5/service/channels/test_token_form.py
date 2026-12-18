"""Форма токена — одна у трёх мест: агент, команда установки, служба хоста."""
from __future__ import annotations

import os

import pytest

from awgbot.core.unit import adapter as core_adapter
from awgbot.proto.errors import ApiError
from tests5.kit.core import contract
from tools import adapter as tool

from . import _make
from .test_adapter import bot, info

BODY = "DUMMY_DUMMY_DUMMY_DU"                                  # 20 знаков тела — нижняя граница

# токен и согласный ответ пяти мест
CASES = [
    ("12345:" + BODY, True),
    ("1234:" + BODY, False),
    ("1" * 20 + ":" + BODY, True),
    ("1" * 21 + ":" + BODY, False),
    ("123456789:" + BODY[:-1], False),
    ("١٢٣٤٥:" + BODY, False),
    ("123456789:" + BODY[:-1] + ".", False),
    ("123456789 " + BODY, False),
]


def _agent(token: str) -> bool:
    from awgbot.agent.channels.telegram._token import shown
    from awgbot.agent.channels.telegram.serves import NoUi
    from awgbot.agent.kernel.wiring import Plug

    try:
        shown(Plug(NoUi()), token)
    except ApiError as e:
        assert (e.data.get("why"), e.data.get("check")) == ("token", "shape"), e
        return False
    return True


def _core(token: str) -> bool:
    fd = contract.scratch_fd((token + "\n").encode())
    try:
        core_adapter.read_token(fd)
    except ApiError as e:
        assert (e.name, e.data.get("why")) == ("invalid", "shape"), e
        return False
    finally:
        try:
            os.close(fd)
        except OSError:
            pass                                               # служба хоста закрывает дескриптор сама
    return True


@pytest.mark.parametrize("token, ok", CASES)
def test_the_three_places_agree_on_the_form(token, ok):
    assert _agent(token) is ok, "агент"
    assert tool.bot_token(token) is ok, "команда установки"
    assert _core(token) is ok, "служба хоста"


@pytest.mark.parametrize("pad", [" ", "\n", " \t", "\r\n"])
def test_a_token_pasted_with_blanks_around_it_is_taken_by_adapter_put(tmp_path, pad):
    token = "123456789:" + BODY
    host = _make.bot_host()
    st = _make.stand_tg(tmp_path, host=host, ui=bot(info(123456789)))
    got = st.api.adapter_put(pad + token + pad)
    assert got.number == 123456789
    assert host.secrets[-1].strip() == token.encode()
