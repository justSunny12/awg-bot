"""Порт профиля администратора: зовётся в транзакции, где у участника появилась роль, и только там; его отказ
откатывает роль, привязку и гашение кода.

Цена ошибки: администратор без профиля до перезапуска агента; или профиль заведён, а роль откатилась — и код
«первый» потерян; или порт дёргается на каждом коде «добавить», «заменить» и повторе.
"""
from __future__ import annotations

import pytest

from awgbot.proto.errors import ApiError

from ._make import why
from .conftest import World


def _calls(w) -> int:
    return len(w.ports.admin_profile.calls)


def test_the_first_code_asks_for_the_profile_once(w):
    code = w.admin_code("first")
    w.claim(code, 500)
    assert _calls(w) == 1


def test_a_refused_profile_rolls_the_first_code_back(w):
    code = w.admin_code("first")
    w.ports.admin_profile.reset().refuse("failed", {"why": "DUMMY"})
    with pytest.raises(ApiError) as e:
        w.claim(code, 500)
    assert why(e) == ("failed", "DUMMY")
    assert w.api.admin() is None, "роль осталась без профиля"
    assert w.api.of_binding("telegram", "500") is None, "привязка осталась без профиля"
    w.ports.admin_profile.reset().answer(None)
    assert w.claim(code, 500).change == "first", "отказ профиля погасил код"


def test_add_and_replace_codes_do_not_ask(w):
    w.claim(w.admin_code("first"), 500)
    before = _calls(w)
    w.claim(w.admin_code("add"), 501)
    w.claim(w.admin_code("replace"), 502)
    assert _calls(w) == before


def test_admin_ensure_asks_only_when_it_makes_the_participant(w):
    w.api.admin_ensure()
    w.api.admin_ensure()
    assert _calls(w) == 1


def test_admin_put_asks_only_when_it_makes_the_participant(w):
    w.appoint()
    w.appoint()
    assert _calls(w) == 1


def test_a_refused_profile_rolls_admin_ensure_back(w):
    w.ports.admin_profile.reset().refuse("failed", {"why": "DUMMY"})
    with pytest.raises(ApiError):
        w.api.admin_ensure()
    assert w.api.admin() is None


def test_the_gateway_names_its_admin_without_a_profile(tmp_path):
    w = World(tmp_path, role="gateway")
    w.claim(w.admin_code("first"), 500)
    assert w.api.admin() is not None and _calls(w) == 0
