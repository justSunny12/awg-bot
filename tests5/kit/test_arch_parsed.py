"""Общий разбор продукта у сторожей (`tests5/kit/arch/paths.py`): файл — один раз на процесс, чужой текст — свой
разбор каждый раз, пустой обход — провал, дерево после сторожей то же.

Цена ошибки: сторожа зелёные над пустым обходом; пометка одного сторожа меняет ответ другого; самопроверка получает
дерево продукта вместо своего образца.
"""
from __future__ import annotations

import ast

import pytest

from tests5.kit.arch import ROOT, parsed, paths, product_trees, reasons

REL = "awgbot/proto/errors.py"


def _text() -> str:
    return (ROOT / REL).read_text(encoding="utf-8")


def test_a_product_file_is_parsed_once_for_all_guards():
    first, second = _text(), _text()
    assert first is not second and parsed(first) is parsed(second) is product_trees()[REL]


def test_an_edited_or_planted_text_never_gets_the_tree_of_the_product():
    text = _text() + "\nX = 1\n"
    assert parsed(text) is not parsed(text), "образец самопроверки остался в памяти процесса"
    assert ast.dump(parsed(text)) != ast.dump(parsed(_text()))


@pytest.mark.parametrize("files", [0, 3])
def test_an_empty_or_a_cut_walk_is_a_failure(tmp_path, monkeypatch, files):
    for n in range(files):
        (tmp_path / f"m{n}.py").write_text("X = 1\n")
    monkeypatch.setattr(paths, "PKG", tmp_path)
    monkeypatch.setattr(paths, "ROOT", tmp_path)
    with pytest.raises(AssertionError, match=f"видит {files} файлов"):
        paths._product_texts.__wrapped__()


def test_a_guard_that_marks_nodes_leaves_the_shared_tree_clean():
    text = _text()
    before = ast.dump(parsed(text), include_attributes=True)
    reasons.bad_reasons(text, "awgbot.proto.errors")
    assert ast.dump(parsed(text), include_attributes=True) == before
    # узлы контекста (`Load`, `Store`) у CPython — одни на все деревья: метка на них не о дереве
    assert not [n for n in ast.walk(parsed(text)) if hasattr(n, "_seen") and hasattr(n, "lineno")]
