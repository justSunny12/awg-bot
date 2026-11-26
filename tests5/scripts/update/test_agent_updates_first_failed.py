"""Отказ установщика в первой половине до остановки службы — без запоздалого
«не обновился до …».

Агент пишет отметку ожидания итога (`update_pending`) до запуска установщика.
Отказ установщика до остановки службы (ядро не собралось, проверка входа идёт,
замок занят у взявшего его) службу не перезапускает: неудачу ступени называет
процесс, который её ждал (шаг набора на сервере, ответ шлюза серверу), а сама
отметка доживала до любого следующего перезапуска — через дни приходил второй,
запоздалый итог. Теперь такой отказ оставляет метку `update-first-failed`
(`awg-bot.sh`), и процесс на старте снимает по ней отметку ожидания без итога;
саму метку — на каждом старте.
"""
from __future__ import annotations

import re

import pytest

from awgbot.agent.updates._host import marks as body
from tests5.kit.shell import flat

pytestmark = pytest.mark.unit


def test_the_mark_is_the_file_the_installer_writes():
    m = re.search(r'^UPDATE_EARLY_FAIL="\$DATA_DIR/([^"]+)"', flat(), re.M)
    assert m and m.group(1) == body.FIRST_FAILED == "update-first-failed"
