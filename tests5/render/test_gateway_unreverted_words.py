"""Слова «не применил и не вернул прежнее»: пояснение `env_unreverted` у бота шлюза, элементы `link_unreverted` и
`env_unreverted` в уведомлении о расхождении у бота сервера.

Цена ошибки: бот шлюза пишет «вернул прежнюю», хотя на шлюзе остался новый конфиг линка; бот сервера называет
расхождение пустым заголовком или вовсе не говорит, что осталось новым; середина многострочного уведомления без
точки или последняя строка с точкой.
"""
from __future__ import annotations

from datetime import timedelta, timezone

import pytest

from awgbot.proto import events as ev
from awgbot.render import events
from awgbot.render.events import ref
from awgbot.render.gateway import doc, drift

TZ = timezone(timedelta(hours=3))
WHY = "DUMMY: причина <b>системы</b>"
SLOT = {"id": 3, "name": "Дача"}


def _drift(items: list[dict]) -> str:
    tmpl = events.find(ev.evt_gateway_config_drift, "", "admin")
    assert tmpl is not None
    return tmpl.marked({"slot": SLOT, "items": items}, TZ)


# ── бот шлюза ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("names", [["env"], ["link"], ["env", "link"]])
def test_the_note_names_what_stayed_new_not_that_it_was_returned(names):
    got = doc.note_line({"code": "env_unreverted", "os": WHY, "names": ", ".join(names)})
    assert got == doc.env_unreverted(names, WHY)
    assert doc.unreverted_left(names) in got
    assert got != doc.env_failed(names, WHY)
    assert "<b>" not in got and "&lt;b&gt;" in got


def test_the_three_cases_say_different_things():
    left = {doc.unreverted_left(n) for n in (["env"], ["link"], ["env", "link"])}
    assert len(left) == 3 and "" not in left
    assert doc.unreverted_left([]) == ""


def test_only_a_link_left_new_adds_the_warning_about_the_connection():
    tail_env = doc.env_unreverted(["env"], WHY).rsplit(". ", 1)[1]
    tail_link = doc.env_unreverted(["link"], WHY).rsplit(". ", 1)[1]
    assert tail_link.startswith(tail_env) and len(tail_link) > len(tail_env)
    assert doc.env_unreverted(["env", "link"], WHY).endswith(tail_link)


# ── бот сервера ──────────────────────────────────────────────────────────────

def test_the_drift_names_both_in_the_head_and_says_what_stayed_new_second():
    items = [{"kind": "env_unreverted", "mine": "", "theirs": ""},
             {"kind": "env", "key": "lan_mode", "mine": "1", "theirs": "0"},
             {"kind": "link_unreverted", "mine": "", "theirs": ""}]
    got = _drift(items)
    rows = [drift.ENV_ROW, (*drift.ENV_KEYS["lan_mode"], "1", "0"), drift.LINK_ROW]
    assert got == drift.drift_text(ref("slot", 3, "Дача"), rows, "", [], "", ["env", "link"])
    lines = got.split("\n")
    assert drift.ENV_ROW[1] in lines[0] and drift.LINK_ROW[1] in lines[0]
    assert doc.unreverted_left(["env", "link"]) in lines[1] and lines[1].endswith("."), \
        "середина уведомления без точки"
    assert len(lines) == 3


def test_a_lone_unreverted_link_ends_the_notice_without_a_period():
    lines = _drift([{"kind": "link_unreverted", "mine": "", "theirs": ""}]).split("\n")
    assert len(lines) == 2 and doc.unreverted_left(["link"]) in lines[1] and not lines[1].endswith(".")


def test_a_plain_contract_says_nothing_about_returning():
    lines = _drift([{"kind": "contract", "mine": "", "theirs": ""}]).split("\n")
    assert len(lines) == 1 and drift.LINK_ROW[1] in lines[0]
