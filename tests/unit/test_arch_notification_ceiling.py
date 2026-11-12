"""Сторож-потолок: уведомлений с готовым текстом (`Notification(…)`) в агенте не
становится больше.

Тела, перенесённые в модули агента как есть, могут строить уведомление
переходным типом ядра — так они отвечали в прежнем слое. Новое место, строящее
его в агенте, — текст для человека там, где должно быть событие: потолок идёт
только вниз, к нулю. Считаются вызовы `Notification(…)` по разбору кода (имя
или атрибут), не строки в описаниях.

Цена ошибки: каждое новое такое место — ещё один текст, который этапу событий
придётся выковыривать из модуля, и ещё одно уведомление, которое бот не сможет
показать по-своему.
"""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

from tests.archkit import PKG

pytestmark = pytest.mark.unit

# только вниз. Одно место добавилось законно: администратор второго сервера назван аккаунтами
# разных людей этого сервера — роль не меняется, администратору одно уведомление
# (evt_reservePair_admin_clash; текста в модуле нет — он у render/reserve). Ещё одно: гость, остановленный
# `back` основы дома, не перенёс хвост из открытия, а сводки отметки С9 нет — строка о неприменённых правках
# отдельным уведомлением сводки С9 (evt_reserveJournal_tail_replaced, c9; текст — у render/reserve). И ещё:
# просьба сменить запись «вручную» после возврата без резерва — отдельным уведомлением со звуком, а не
# строкой итога (evt_reserveSwitch_dns_record_manual_needed, forced; решение о склейках уведомлений).
CEILING = 110


def calls(src: str) -> int:
    n = 0
    for node in ast.walk(ast.parse(src)):
        if isinstance(node, ast.Call):
            fn = node.func
            name = fn.id if isinstance(fn, ast.Name) else fn.attr if isinstance(fn, ast.Attribute) else ""
            n += name == "Notification"
    return n


def count(root: Path = PKG / "agent") -> dict[str, int]:
    out = {}
    for path in sorted(root.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        got = calls(path.read_text(encoding="utf-8"))
        if got:
            out[path.relative_to(PKG.parent).as_posix()] = got
    return out


def test_notifications_in_the_agent_do_not_grow():
    found = count()
    total = sum(found.values())
    assert total <= CEILING, (
        f"Notification(…) в агенте: {total} при потолке {CEILING} — только вниз; новое — событием, "
        f"а не текстом в модуле: {found}")


def test_the_count_sees_a_name_and_an_attribute_and_skips_text():
    src = ('"""Notification(1, "x") в описании не считается"""\n'
           "from awgbot.agent.kernel import transit\n"
           "a = Notification(1, 'x')\n"
           "b = transit.Notification(1, text='y')\n"
           "c = 'Notification(2)'\n")
    assert calls(src) == 2
