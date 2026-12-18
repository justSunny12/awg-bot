"""Форма токена — одна у четырёх мест: агент, команда установки, служба хоста и токен бота шлюза на сервере."""
from __future__ import annotations

import os

import pytest

from awgbot.agent.slots.bot import token as slot_token
from awgbot.core.unit import adapter as core_adapter
from awgbot.proto.errors import ApiError
from tests5.kit.core import contract
from tools import adapter as tool

from . import _make
from .test_adapter import bot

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


def _agent(tmp_path, token: str) -> bool:
    st = _make.stand_tg(tmp_path, ui=bot())
    try:
        st.api.probe(token)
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
def test_the_four_places_agree_on_the_form(tmp_path, token, ok):
    assert _agent(tmp_path, token) is ok, "агент"
    assert tool.bot_token(token) is ok, "команда установки"
    assert _core(token) is ok, "служба хоста"
    assert slot_token.form_ok(token) is ok, "токен бота шлюза на сервере"




@pytest.mark.parametrize("pad", [" ", "\n", " \t", "\r\n"])
def test_a_token_pasted_with_blanks_around_it_is_taken_by_the_probe_and_the_lay(tmp_path, pad):
    token = "123456789:" + BODY
    (tmp_path / "probe").mkdir()
    (tmp_path / "lay").mkdir()
    st = _make.stand_tg(tmp_path / "probe", ui=bot())
    assert st.api.probe(pad + token + pad).id == 123456789
    host = _make.bot_host()
    st = _make.stand_tg(tmp_path / "lay", host=host)
    host.restarted.clear()                             # привет бота после перезапуска здесь не нужен
    got = st.api.adapter_lay(pad + token + pad)
    assert got.number == 123456789
    assert host.secrets[-1].strip() == token.encode(), "служба хоста получила токен с пробельными"
