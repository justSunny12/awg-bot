"""Общий помощник следа перенесённого раздела настроек — под строгой проверкой типов,
как соседние модули `awgbot/common`; сам строгий прогон — у сторожа типов.

Цена ошибки: помощник, которым пользуются и обновление, и восстановление копии,
выпадает из строгой проверки — правка с неверным типом аргумента проходит молча.
"""
from __future__ import annotations

import pytest

from tests.unit.test_arch_types import _mypy_files, covered

pytestmark = pytest.mark.unit


def test_the_moved_settings_helper_is_in_the_strict_list():
    assert covered("awgbot/common/movedconf.py", _mypy_files())
