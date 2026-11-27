"""Причина, по которой скрипт обвязки шлюза не поставил VPN-транзит, — кодом в `LAN_ERROR` файла итога.

Цена ошибки: агент читает `LAN_ERROR` перечнем `core.link.model.LanFail`; фраза или опечатка в коде там — поле
пусто, и сервер не узнаёт, почему VPN-транзит не встал. Сверка статическая: первое слово каждого вызова
`lan_fail` — код из перечня, и каждый код перечня выпускает ровно один вызов.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import get_args

import pytest

from awgbot.core.link.model import LanFail

pytestmark = pytest.mark.unit

SCRIPT = Path(__file__).resolve().parents[3] / "install" / "routing-gw-setup.sh"
CODES = frozenset(get_args(LanFail)) - {""}


def _calls() -> list[str]:
    text = SCRIPT.read_text(encoding="utf-8")
    return re.findall(r"(?<![\w-])lan_fail\s+(\S+)\s+\"", text)


def test_every_lan_fail_call_starts_with_a_code_from_the_list():
    got = _calls()
    assert got, "вызовов lan_fail с фразой в скрипте нет"
    assert [c for c in got if c not in CODES] == [], "первое слово вызова — не код из LanFail"


def test_every_code_of_the_list_has_exactly_one_call():
    assert sorted(_calls()) == sorted(CODES), "коды LanFail и вызовы lan_fail разошлись"


def test_lan_fail_writes_its_first_word_to_lan_error():
    text = SCRIPT.read_text(encoding="utf-8")
    body = re.search(r"^lan_fail\(\)\s*\{(.*)\}\s*$", text, re.M)
    assert body is not None, "нет функции lan_fail"
    assert 'LAN_ERROR="$1"' in body.group(1), "в LAN_ERROR идёт не код"
