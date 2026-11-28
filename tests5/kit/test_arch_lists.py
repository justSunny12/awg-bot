"""Самопроверка сверки с закрытым перечнем (`tests5/kit/arch/lists.py`) на подложенном перечне.

Цена ошибки: сверка, пропускающая новую строку или строку, которой в дереве уже нет, превращает
перечень сторожа в разрешение: новое нарушение проходит молча, а снятое оставляет запас следующему.
"""
from __future__ import annotations

from tests5.kit.arch import closed_list_problems


def test_the_list_check_catches_newcomers_stale_lines_and_a_loose_ceiling(tmp_path, monkeypatch):
    listed = tmp_path / "list.txt"
    listed.write_text("# шапка\na → x (не договор)\nb → y (закрытое)\n", encoding="utf-8")
    monkeypatch.setattr("tests5.kit.arch.ROOT", tmp_path)
    assert closed_list_problems({"a → x (не договор)", "b → y (закрытое)"}, listed, 2) == ("", "")
    grown, _ = closed_list_problems({"a → x (не договор)", "b → y (закрытое)", "c → z (не договор)"}, listed, 2)
    assert "c → z" in grown, "новая строка не названа"
    _, gone = closed_list_problems({"a → x (не договор)"}, listed, 2)
    assert "b → y" in gone, "строка, которой в дереве нет, не названа"
    grown, gone = closed_list_problems({"a → x (не договор)", "b → y (закрытое)"}, listed, 1)
    assert grown and not gone, "перечень длиннее потолка прошёл"
    _, gone = closed_list_problems({"a → x (не договор)", "b → y (закрытое)"}, listed, 3)
    assert gone, "потолок выше перечня прошёл"
