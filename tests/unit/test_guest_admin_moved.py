"""Гостевой экземпляр говорит администратору основы о переезде (awgbot/runtime/main/guest.py
`_tell_admin_moved`, текст awgbot/bot/texts/reserve/guest.py `moved_here`).

После переезда не его кнопкой (сервер не отвечал, недоступен из РФ, аварийный код) бот основы
начинает отвечать с резерва, а её администратор об этом не знал: сообщение приходило только
администратору резерва, в чужой чат. Теперь гость при первой постановке вебхука в этом
переезде пишет администратору основы — почему, с какого момента и как вернуть.

Цена ошибки: администратор узнаёт о переезде своего сервера из чужого чата или не узнаёт
вовсе; сообщение на каждую повторную постановку вебхука (перезапуск гостя, возврат Telegram
после пульта) — шум в те минуты, когда человеку и так не до него; сообщение о переезде
своей же кнопкой — лишнее; сбой отправки, уронивший цикл гостя, — бот основы без ответа.
"""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

from awgbot.bot.texts.reserve import guest as gt
from awgbot.common import config
from awgbot.runtime.main import guest as guest_main
from tests.conftest import FakeBot

pytestmark = pytest.mark.unit

STATE = {"name": "Beta", "own_name": "Alpha", "since": "2026-11-05T14:05:00+03:00", "reason": "dead"}


class _Svc:
    def __init__(self, state=None, fail: bool = False) -> None:
        self.state, self.fail = dict(state or STATE), fail

    def guest_state(self) -> dict:
        if self.fail:
            raise RuntimeError("DUMMY отказ")
        return dict(self.state)


@pytest.mark.parametrize("reason", ["dead", "rf", "code", "nogw", ""])
def test_a_move_not_by_the_button_is_told_with_the_names_and_the_way_back(reason):
    text = gt.moved_here({**STATE, "reason": reason})
    assert text and "«Alpha»" in text and "«Beta»" in text
    assert not text.rstrip().endswith("."), "уведомление — без точки в конце"


def test_the_reasons_read_differently_and_a_button_move_says_nothing():
    texts = {r: gt.moved_here({**STATE, "reason": r}) for r in ("dead", "rf", "code")}
    assert len(set(texts.values())) == 3, texts
    assert gt.moved_here({**STATE, "reason": "button"}) == ""


def test_names_are_escaped():
    text = gt.moved_here({**STATE, "own_name": "<b>A", "name": "B&C"})
    assert "<b>A" not in text and "&lt;b&gt;A" in text and "B&amp;C" in text


async def test_the_administrator_of_the_primary_gets_one_message(monkeypatch):
    monkeypatch.setattr(config, "ADMIN_ID", 4242)
    bot = FakeBot()
    await guest_main._tell_admin_moved(bot, _Svc())
    sent = [r for r in bot.records if r[0] == "send_message"]
    assert len(sent) == 1 and sent[0][1] == 4242 and sent[0][2] == gt.moved_here(STATE), bot.records


async def test_a_button_move_sends_nothing():
    bot = FakeBot()
    await guest_main._tell_admin_moved(bot, _Svc({**STATE, "reason": "button"}))
    assert bot.records == []


async def test_a_failure_does_not_break_the_guest_loop(caplog):
    bot = FakeBot()
    await guest_main._tell_admin_moved(bot, _Svc(fail=True))          # не бросает
    assert bot.records == [] and "DUMMY отказ" in caplog.text


def test_it_is_said_only_at_the_first_webhook_of_the_move():
    """Признак «первая постановка» снимается ДО постановки вебхука и до отметки о ней — иначе
    после отметки он всегда ложен, а без проверки сообщение шло бы на каждую постановку."""
    src = Path(guest_main.__file__).read_text(encoding="utf-8")
    tree = ast.parse(src)
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "_tell_admin_moved"]
    assert len(calls) == 1, "сообщение шлётся не из одного места"
    line = calls[0].lineno
    lines = src.splitlines()
    guard = next(i for i in range(line - 1, 0, -1) if "if first_take" in lines[i])
    assert line - 1 - guard <= 1, "вызов не под проверкой первой постановки"
    first = next(i for i, ln in enumerate(lines) if "first_take = " in ln and "guest_hook_was_set" in ln)
    hook = next(i for i, ln in enumerate(lines) if i > first and "set_webhook(bot, dp)" in ln)
    mark = next(i for i, ln in enumerate(lines) if i > first and "guest_hook_set_mark" in ln)
    assert first < hook < mark < line - 1, (first, hook, mark, line)
