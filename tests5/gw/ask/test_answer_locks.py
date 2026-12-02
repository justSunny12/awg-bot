"""Ответы с двух сторон разом (чат бота шлюза и терминал): «кто первым, тот решил» — в пределах раздела; ответ на
другой раздел первого не ждёт.

Цена ошибки: ответ про аплинк (до двух минут на пробу) держит ответ про почту или копию настроек — терминал висит без
причины; два ответа на один вопрос идут к владельцу разом — вопрос применяется дважды.
"""
from __future__ import annotations

import threading
from typing import Any

import pytest

from awgbot.agent.gw.ask.model import Answered

from ._make import PRINT_A, Owner, ask_stand, question

LIMIT_S = 10.0                    # предел провала: второй ответ, вставший за первым, его не дождётся
CEILING_S = 0.2                   # фора: поток, вставший за замком, за это время не кончит


def _second(st: Any, section: str, box: dict[str, Any]) -> threading.Thread:
    """Второй ответ в своём потоке; фора считается с момента, когда поток уже вошёл в вызов (`go`), а не с его
    запуска: под нагрузкой запуск потока сам съел бы фору."""
    go = threading.Event()

    def run() -> None:
        go.set()
        box["out"] = st.api.answer(section, PRINT_A, True)
    t = threading.Thread(target=run)
    t.start()
    assert go.wait(LIMIT_S), "поток второго ответа не начался"
    return t


def test_an_answer_on_another_section_does_not_wait_for_a_long_answer(tmp_path):
    """Пока владелец решает про аплинк, ответ про почту приходит и кончается."""
    st, (rekey, cfg, keep) = ask_stand(tmp_path)
    cfg.hang(question("uplink"))
    cfg.hang(question("mail"))
    box: dict[str, Any] = {}

    def outcome(section: str, server_print: str, accept: bool) -> Answered:
        if section == "uplink":
            t = _second(st, "mail", box)
            t.join(LIMIT_S)
            box["done"] = not t.is_alive()
        return Answered(section=section, accepted=accept)          # type: ignore[arg-type]

    cfg.outcome = outcome
    assert st.api.answer("uplink", PRINT_A, True).section == "uplink"
    assert box.get("done") is True, "ответ про почту ждал ответа про аплинк"
    assert box["out"] == Answered(section="mail", accepted=True)


@pytest.mark.parametrize(("first", "then"), [("admin", "admin"), ("keep_dev", "keep_same")])
def test_answers_on_one_question_go_to_the_owner_one_at_a_time(tmp_path, first, then):
    """Второй ответ на тот же вопрос (два раздела копии настроек — один вопрос) встаёт за первым и до владельца не
    доходит, пока первый не кончил."""
    st, (rekey, cfg, keep) = ask_stand(tmp_path)
    owner: Owner = cfg if first == "admin" else keep
    owner.hang(question(first))                                         # type: ignore[arg-type]
    box: dict[str, Any] = {}
    inside = [0]
    most = [0]
    trail: list[tuple[int, str]] = []                   # (поток, «in» | «out») — вход к владельцу и выход от него

    def outcome(section: str, server_print: str, accept: bool) -> Answered:
        trail.append((threading.get_ident(), "in"))
        inside[0] += 1
        most[0] = max(most[0], inside[0])
        if "thread" not in box:
            box["thread"] = _second(st, then, box)
            box["thread"].join(CEILING_S)
            box["alive"] = box["thread"].is_alive()
        inside[0] -= 1
        trail.append((threading.get_ident(), "out"))
        return Answered(section=section, accepted=accept)          # type: ignore[arg-type]

    owner.outcome = outcome
    st.api.answer(first, PRINT_A, True)                                 # type: ignore[arg-type]
    box["thread"].join(LIMIT_S)
    assert box["alive"] is True, "второй ответ на тот же вопрос не встал за первым"
    assert most[0] == 1, "два ответа на один вопрос у владельца разом"
    # и опоздав к форе, второй ответ не входит к владельцу раньше, чем первый от него вышел
    me = threading.get_ident()
    assert trail[:2] == [(me, "in"), (me, "out")] and all(who != me for who, _ in trail[2:]), \
        f"второй ответ вошёл к владельцу посреди первого: {trail}"
    assert box["out"] == Answered(section=then, accepted=True)          # type: ignore[arg-type]
