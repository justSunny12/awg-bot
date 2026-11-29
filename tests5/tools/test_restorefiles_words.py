"""`tools/restorefiles.py` — слова отказа и линки слотов для сценария восстановления.

Свойства: `why` печатает причину словами из показа (одни с чатом), разошедшийся план — своей фразой; `links` —
только имена по форме имени интерфейса из `slots[].link_if` итога слияния; файла нет — код 2.
"""
from __future__ import annotations

import json

import pytest

from awgbot.render.restore import restore_why
from tools import restorefiles

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("args", [["merge", "plan changed"], ["decrypt"], ["DUMMY-unknown"]])
def test_why_prints_the_words_of_the_render(capsys, args):
    assert restorefiles.main(["why", *args]) == 0
    assert capsys.readouterr().out.strip() == restore_why(*args)


def test_links_are_the_slot_links_of_the_merge_by_form(tmp_path, capsys):
    path = tmp_path / "merge.json"
    path.write_text(json.dumps({"slots": [{"link_if": "awglink2"}, {"link_if": "bad name; x"}, {"link_if": 5},
                                          {"link_if": "../x"}, "DUMMY"]}))
    assert restorefiles.main(["links", str(path)]) == 0
    assert capsys.readouterr().out.split() == ["awglink2"]


def test_links_of_a_missing_file_is_code_2(tmp_path):
    assert restorefiles.main(["links", str(tmp_path / "none.json")]) == 2
