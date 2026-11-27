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


def test_the_start_takes_the_mark_even_without_an_awaited_update(u):
    """Ожидаемого обновления нет (отметку ожидания уже сняли или её не было) — метка всё равно снимается
    на старте: иначе она погасила бы ожидание итога следующего, настоящего обновления."""
    u.p.marks.put(FIRST_FAILED, "5.0.1\n")
    u.st.start(after_listen=False)
    assert not u.p.marks.has(FIRST_FAILED), "метка пережила старт без ожидаемого обновления"
    assert not {k for k, _ in u.st.events.kinds()} & {"evt_softwareUpdate_applied", "evt_softwareUpdate_not_applied"}
