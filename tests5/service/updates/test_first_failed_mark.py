"""Метка отказа первой половины обновления (`update-first-failed`) у агента: чтение снимает
её с первого раза, версия — первое слово, пустая метка — пустая версия.

Цена ошибки: метка, пережившая чтение, — каждый следующий старт гасит ожидание итога
настоящего обновления; хвост строки в версии — чужие слова в уведомлении.
"""
from __future__ import annotations

import pytest

from awgbot.agent.updates._host.marks import FIRST_FAILED, Marks


@pytest.mark.parametrize("text, got", [("5.0.1\n", "5.0.1"), ("\n", ""), ("5.0.1 DUMMY tail\n", "5.0.1")])
def test_taking_the_mark_reads_the_version_and_removes_it(tmp_path, text, got):
    (tmp_path / FIRST_FAILED).write_text(text, encoding="utf-8")
    marks = Marks(tmp_path)
    assert marks.first_failed_take() == got
    assert not (tmp_path / FIRST_FAILED).exists()
    assert marks.first_failed_take() is None, "метка снята не с первого раза"
