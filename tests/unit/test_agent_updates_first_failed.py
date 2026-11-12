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

from awgbot.agent.updates.self import _common, _markhost
from awgbot.agent.updates.self import marks as body
from tests.botscript import flat
from tests.unit.test_agent_updates_marks import Host, path
from tests.updatesselfstand import INSTALLED, Stand

pytestmark = pytest.mark.unit


@pytest.fixture
def host(monkeypatch) -> Host:
    """Подставной хост меток — тот же, что у тестов меток (файлы словарём)."""
    st = Host()
    monkeypatch.setattr(_markhost, "_host", st.wired())
    return st


def test_the_mark_is_the_file_the_installer_writes():
    m = re.search(r'^UPDATE_EARLY_FAIL="\$DATA_DIR/([^"]+)"', flat(), re.M)
    assert m and m.group(1) == body.FIRST_FAILED_FILE == "update-first-failed"


@pytest.mark.parametrize("text, got", [("5.0.1\n", "5.0.1"), ("\n", ""), ("5.0.1 DUMMY tail\n", "5.0.1")])
def test_taking_the_mark_reads_the_version_and_removes_it(host, text, got):
    host.files[path("update-first-failed")] = text
    assert body.first_failed_take() == got
    assert path("update-first-failed") not in host.files
    assert body.first_failed_take() is None, "метка снята не с первого раза"


def test_the_start_after_an_early_refusal_clears_the_mark_without_a_result():
    st = Stand()
    st.db.data[_common.PENDING_KEY] = "v9.9.9"
    st.first_failed = "9.9.9"
    got = st.built().on_start()
    assert got.applied is None, "запоздалый итог после отказа установщика до остановки службы"
    assert st.db.data[_common.PENDING_KEY] == "" and st.first_failed is None


def test_the_mark_is_taken_on_a_start_without_a_pending_update():
    st = Stand()
    st.first_failed = ""
    assert st.built().on_start().applied is None
    assert st.first_failed is None, "метка пережила старт"


def test_without_the_mark_the_start_says_the_result_as_before():
    st = Stand()
    st.db.data[_common.PENDING_KEY] = "v9.9.9"
    got = st.built().on_start().applied
    assert got is not None and not got.ok and got.installed == INSTALLED
