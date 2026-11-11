"""Год в датах на экранах и в уведомлениях: двумя цифрами и только когда он не
текущий — карточка шлюза («💾 Настройки бота шлюза в резервной копии: на …»),
уведомление шлюза о полученных настройках, раздел «💾 Бэкапы» (шлюз не на
связи), вопрос и итог восстановления, вопросы о настройках в чате шлюза.
Исключение — подпись резервной копии: она же тело письма, а письмо лежит
годами, — там год всегда.

Цена ошибки: «11.11.26 16:07» в ноябре 2026-го — лишние знаки на каждой
строке, вразрез с остальными экранами; подпись копии без года — письмо через
год не скажет, от какого оно года.
"""
from __future__ import annotations

import datetime

import pytest

from awgbot.util import timeutil

pytestmark = pytest.mark.unit


def _iso(days_ago: int) -> str:
    return timeutil.to_iso(timeutil.now() - datetime.timedelta(days=days_ago))


def _yy(iso: str) -> str:
    return timeutil.parse_iso(iso).astimezone(timeutil.TZ).strftime(".%y")


def test_the_gateway_card_keeps_the_year_out_this_year_and_in_for_another():
    from awgbot.bot.texts.routing.card import keep_line
    now, old = _iso(0), _iso(400)
    line = keep_line({"state": "saved", "at": now})
    assert line.startswith("💾 Настройки бота шлюза в резервной копии: на ") and _yy(now) + " " not in line, line
    assert line.endswith(timeutil.iso_dt(now)), line
    assert _yy(old) + " " in keep_line({"state": "saved", "at": old})


def test_the_gateway_notice_of_received_settings_follows_the_rule():
    from awgbot.domain.notices.gateway import keep_received
    now, old = _iso(0), _iso(400)
    assert keep_received([], now).endswith(f"как на {timeutil.iso_dt(now)}")
    assert _yy(now) + " " not in keep_received([], now)
    assert _yy(old) + " " in keep_received([], old)


def test_the_backup_section_and_the_restore_dialog_follow_the_rule():
    from awgbot.domain.notices import backup as nb
    now = _iso(0)
    line = nb.slot_backup_line("«gw»", "offline", now, now)
    assert line == f"🟡 «gw» не на связи с {timeutil.iso_date_ui(now)} — в резервной копии его настройки на " \
                   f"{timeutil.iso_date_ui(now)}", line
    assert nb._when(now) == timeutil.iso_dt(now) and _yy(now) + " " not in nb._when(now)
    old = _iso(400)
    assert nb._date(old).endswith(_yy(old)) and _yy(old) + " " in nb._when(old)


def test_the_caption_of_a_backup_keeps_the_year_it_is_the_letter_too():
    from awgbot.domain.notices import backup as nb
    now = _iso(0)
    cap = nb.backup_caption("11.11.26 16:07 (UTC+5)", ["«gw»"], [("«gw»", now, now)])
    assert f"не на связи с {timeutil.iso_date_yy(now)} — его настройки в резервной копии на " \
           f"{timeutil.iso_date_yy(now)}" in cap, cap


def test_the_questions_in_the_gateway_chat_follow_the_rule():
    from awgbot.bot.texts.gateway import ask
    now, old = _iso(0), _iso(400)
    assert ask._date(now) == timeutil.iso_date_ui(now) and not ask._date(now).endswith(_yy(now))
    assert ask._date(old).endswith(_yy(old))
