"""Форма токена бота у агента (`probe`), у команды установки (`tools/adapter.py`) и у службы хоста (`read_token`):
внутри номера 5–20 цифр они согласны; расходятся только номером длиннее 20 цифр — служба хоста шире.

Цена ошибки: токен, который пропустил агент, служба хоста отвергает формой — смена токена отказывает уже после
«проверяю токен», а у команды установки — без внятной причины.
"""
from __future__ import annotations

import os

import pytest

from awgbot.core.unit import adapter as core_adapter
from awgbot.proto.errors import ApiError
from tests5.kit.core import contract
from tools import adapter as tool

from . import _make
from .test_adapter import bot

BODY = "DUMMY_DUMMY_DUMMY_DU"                                  # 20 знаков тела — нижняя граница

# токен, агент и команда, служба хоста
CASES = [
    ("12345:" + BODY, True, True),
    ("1234:" + BODY, False, False),
    ("1" * 20 + ":" + BODY, True, True),
    ("1" * 21 + ":" + BODY, False, True),                      # служба хоста шире: номер без верхней границы
    ("123456789:" + BODY[:-1], False, False),
    ("١٢٣٤٥:" + BODY, False, False),
    ("123456789:" + BODY[:-1] + ".", False, False),
    ("123456789 " + BODY, False, False),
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


@pytest.mark.parametrize("token, agent, core", CASES)
def test_the_agent_the_command_and_the_host_service_agree_on_the_form(tmp_path, token, agent, core):
    assert _agent(tmp_path, token) is agent
    assert (tool.TOKEN_FORM.fullmatch(token) is not None) is agent, "форма команды разошлась с агентом"
    assert _core(token) is core
