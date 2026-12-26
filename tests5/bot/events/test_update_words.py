"""Уведомления об обновлении сервера AWG и шлюзов — как их видит администратор: текст вместе с кнопками строки.

Доступная версия и итог самообновления — заголовок выделен, список изменений — раскрываемой цитатой и не выводит
сообщение за предел Telegram, обрезанный список кончается ссылкой на страницу выпуска; без списка — одна строка без
пустого хвоста. «Не применилось» называет обе версии и журнал юнита самообновления, списка изменений в нём нет.
Каждая кнопка, которую называют слова семейства (догон, следование, «не вернулся», откат сторожем, снимок прежних
данных), — либо под этим же уведомлением с той же подписью, либо на экране обновлений, названном полным путём.

Цена ошибки: администратор ищет кнопку, которой под сообщением нет, или раздел, которого нет в настройках; длинный
список изменений роняет отправку уведомления о новой версии целиком.
"""
from __future__ import annotations

import re
from datetime import timezone
from typing import Any

import pytest

from awgbot.bot.events import compose
from awgbot.bot.events.reads import Extras
from awgbot.proto import events as ev
from awgbot.render import chat, fleet, updates
from tests5.bot.events._kit import event, sample_fields

UTC = timezone.utc
HREF = compose.screen_href("alpha_bot")
SLOT = {"id": 2, "name": "Pi4"}
QUOTE = "<blockquote expandable>"
# кнопка в словах — подпись в ёлочках, которая начинается знаком, а не буквой или ссылкой (имя шлюза — ссылкой)
_LABEL = re.compile(r"«([^»<]+)»")


def _note(kind: str, variant: str = "", **fields: Any) -> compose.Note:
    out = compose.note(event(kind, variant, fields={**sample_fields(kind, variant), **fields}), tz=UTC, href=HREF,
                       extras=Extras())
    assert isinstance(out, compose.Note)
    return out


def _buttons(note: compose.Note) -> set[str]:
    return {b.text for row in note.markup.inline_keyboard for b in row} if note.markup is not None else set()


def _named(text: str) -> set[str]:
    return {x for x in _LABEL.findall(text) if x and not x[0].isalnum()}


# ── доступная версия и итог самообновления ──────────────────────────────────

@pytest.mark.parametrize("kind", [ev.evt_softwareUpdate_available, ev.evt_softwareUpdate_applied])
def test_the_changes_go_under_a_bold_head_in_an_expandable_quote(kind):
    text = _note(kind, version="1.3.0", installed="1.2.3", body="- одно <b>\n- другое").text
    head, rest = text.split("\n", 1)
    assert "<b>" in head and "v1.3.0" in head and head.endswith(("</b>", "v1.2.3"))
    assert rest.startswith(QUOTE) and rest.endswith("</blockquote>")
    assert "- одно &lt;b&gt;\n- другое" in rest, "список изменений не экранирован или собран не по строкам"


@pytest.mark.parametrize("kind", [ev.evt_softwareUpdate_available, ev.evt_softwareUpdate_applied])
def test_without_changes_the_notice_is_one_line(kind):
    text = _note(kind, version="1.3.0", installed="1.2.3", body="").text
    assert "\n" not in text and QUOTE not in text and "v1.3.0" in text


@pytest.mark.parametrize("kind", [ev.evt_softwareUpdate_available, ev.evt_softwareUpdate_applied])
def test_a_long_list_is_cut_under_the_limit_and_ends_with_the_release_page(kind):
    body = "\n".join(f"- правка номер {n} & ещё <слово>" for n in range(600))
    text = _note(kind, version="1.3.0", installed="1.2.3", body=body, repo="example/fork").text
    assert len(text) <= updates.TG_LIMIT
    assert text.endswith(f"{updates.changelog_link('v1.3.0', 'example/fork')}</blockquote>")
    assert "\n…\n" in text and "правка номер 0 " in text


def test_a_list_that_fits_is_whole_and_has_no_link():
    body = "\n".join(f"- правка {n}" for n in range(20))
    text = _note(ev.evt_softwareUpdate_available, version="1.3.0", installed="1.2.3", body=body).text
    assert "- правка 19</blockquote>" in text and "github.com" not in text


def test_not_applied_names_both_versions_and_the_journal_of_the_self_update():
    text = _note(ev.evt_softwareUpdate_not_applied, version="1.3.0", installed="1.2.3").text
    assert "\n" not in text and QUOTE not in text
    assert text.index("v1.3.0") < text.index("</b>") < text.index("v1.2.3")
    assert text.endswith(updates.SELF_JOURNAL)


# ── кнопки, которые называют слова ──────────────────────────────────────────

FAMILY = (
    (ev.evt_gateway_catchup_failed, "retry", {"slot": SLOT, "reason": "gateway", "code": "fetch", "tries": 1}),
    (ev.evt_gateway_catchup_failed, "final", {"slot": SLOT, "reason": "gateway", "code": "fetch", "tries": 4}),
    (ev.evt_gateway_caught_up, "", {"slot": SLOT}),
    (ev.evt_gateway_followed, "up", {"slot": SLOT}),
    (ev.evt_gateway_followed, "down", {"slot": SLOT}),
    (ev.evt_gateway_revert_failed, "run", {"slot": SLOT, "reason": "gw_revert_no_answer", "prev": "1.2.3"}),
    (ev.evt_gateway_revert_failed, "back", {"slot": SLOT, "reason": "gateway", "code": "revert", "prev": "1.2.3"}),
    (ev.evt_softwareUpdate_rolled_back, "", {}),
    (ev.evt_softwareUpdate_prev_data_dropped, "", {"gateway": True}),
    (ev.evt_softwareUpdate_prev_data_dropped, "", {}),
    (ev.evt_softwareUpdate_available, "", {}),
    (ev.evt_softwareUpdate_applied, "", {}),
    (ev.evt_softwareUpdate_not_applied, "", {}),
)


@pytest.mark.parametrize("kind,variant,fields", FAMILY, ids=[f"{k}.{v}" for k, v, _ in FAMILY])
def test_every_button_the_words_name_is_under_the_notice_or_on_the_updates_screen(kind, variant, fields):
    note = _note(kind, variant, **fields)
    elsewhere = note.text.replace(fleet.PLACE, "")
    assert _named(elsewhere) <= _buttons(note), "слова называют кнопку, которой под уведомлением нет"
    assert "раздел" not in note.text, "место названо не путём экрана"


def test_the_last_catchup_failure_says_where_to_retry_after_the_notice_is_hidden():
    note = _note(ev.evt_gateway_catchup_failed, "final", slot=SLOT, reason="gateway", code="fetch", tries=4)
    assert fleet.PLACE in note.text and _named(note.text.replace(fleet.PLACE, "")) == _buttons(note) - {chat.HIDE}


def test_both_not_back_words_lead_to_the_updates_screen_or_the_button_of_the_whole_fleet():
    run = _note(ev.evt_gateway_revert_failed, "run", slot=SLOT, reason="gw_revert_no_answer").text
    back = _note(ev.evt_gateway_revert_failed, "back", slot=SLOT, reason="gateway", code="revert").text
    assert fleet.PLACE in run
    assert len(_named(run.replace(fleet.PLACE, ""))) == 1 and len(_named(back)) == 2
