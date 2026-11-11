"""Сообщения о проверке входа: строение, а не дословный текст (формулировки
ещё идут на вычитку).

Цена ошибки: администратор, увидевший сообщение в чате, не понимает, его ли
это действие и что именно меняется; срок «3 минуты» при 90 секундах — человек
не успевает проверить вход; адрес с «<» ломает разметку сообщения, и оно не
приходит вовсе.
"""
from __future__ import annotations

import pytest

from awgbot.domain import fwtrial
from awgbot.domain.notices import firewall as notes

pytestmark = pytest.mark.unit

BY = {"channel": "ssh", "user": "admin"}
OLD_BY = {"channel": "SSH", "user": "admin"}         # так канал терминала писали записи прежних выпусков
HEAD = "Изменения в списке адресов, которым разрешён SSH-доступ к серверу, <b>не применены</b> — "


@pytest.mark.parametrize("seconds, want", [(180, "3 минуты"), (60, "1 минуту"), (900, "15 минут"),
                                           (1260, "21 минуту"), (660, "11 минут"), (90, "90 секунд"),
                                           (121, "121 секунду"), (30, "30 секунд"), (32, "32 секунды"),
                                           (0, "1 секунду")])
def test_span_is_whole_minutes_or_exact_seconds(seconds, want):
    assert notes.span(seconds) == want


def test_the_start_message_names_the_channel_the_user_and_the_term():
    text = notes.trial_started({"allow": ["203.0.113.7/32"], "was": None, "seconds": 90, "by": BY})
    head, *rest = text.split("\n")
    assert head.startswith("<b>") and head.endswith("(SSH, user: admin)</b>"), head
    assert "90 секунд" in text, "срок — без округления до минут"
    assert "Доступ ограничен адресами:\n<code>203.0.113.7/32</code>" in text


def test_the_start_message_lists_added_and_removed_addresses_one_per_line():
    text = notes.trial_started({"allow": ["203.0.113.7/32", "192.0.2.1/32"], "seconds": 180, "by": BY,
                                "was": ["203.0.113.7/32", "198.51.100.9/32", "198.51.100.10/32"]})
    assert "Добавлены адреса:\n<code>192.0.2.1/32</code>" in text
    assert "Удалены адреса:\n<code>198.51.100.9/32</code>\n<code>198.51.100.10/32</code>" in text
    assert "203.0.113.7" not in text, "неизменный адрес в «что меняется» — шум"


def test_addresses_and_names_are_escaped():
    text = notes.trial_started({"allow": ["<b>x</b>"], "was": None, "seconds": 180,
                                "by": {"channel": "SSH", "user": "a<b"}})
    assert "<code>&lt;b&gt;x&lt;/b&gt;</code>" in text and "user: a&lt;b" in text


def test_outcomes_say_what_is_in_force():
    rec = {"allow": ["203.0.113.7/32"], "was": ["198.51.100.9/32"], "seconds": 180, "by": BY}
    ok = notes.trial_outcome(fwtrial.CONFIRMED, rec)
    assert ok.startswith("<b>Изменён ") and "(SSH, user: admin)" in ok and "Добавлены адреса" in ok
    for outcome in (fwtrial.ROLLED, fwtrial.EXPIRED):
        text = notes.trial_outcome(outcome, rec)
        assert text.startswith("Изменения в списке адресов, которым разрешён SSH-доступ к серверу, <b>")
        assert "Возвращён список адресов:\n<code>198.51.100.9/32</code>" in text
    cut = notes.trial_outcome(fwtrial.CUT, rec)
    assert "прервано другим действием" in cut
    assert "Возвращён доступ со всех адресов" in notes.trial_outcome(fwtrial.ROLLED, {**rec, "was": None})


def test_the_outcome_tells_what_is_in_force_at_the_end_not_before_the_trial():
    """Пробу сняло действие, само сменившее фильтр (адрес добавили из чата):
    «возвращён» — тот список, что действует сейчас."""
    rec = {"allow": ["203.0.113.7/32"], "was": ["198.51.100.9/32"], "now": ["198.51.100.9/32", "192.0.2.1/32"],
           "seconds": 180, "by": BY}
    text = notes.trial_outcome(fwtrial.CUT, rec)
    assert "Возвращён список адресов:\n<code>198.51.100.9/32</code>\n<code>192.0.2.1/32</code>" in text
    assert "Возвращён доступ со всех адресов" in notes.trial_outcome(fwtrial.CUT, {**rec, "now": None})


@pytest.mark.parametrize("ended_by, tail", [
    ({"channel": "bot"}, "отмена из бота"),
    ({"channel": "ssh", "user": "admin"}, "отмена из SSH"),
    ({"channel": "SSH", "user": "admin"}, "отмена из SSH"),
    (None, "отмена"),
    ({}, "отмена"),
    ({"channel": "pigeon"}, "отмена"),
], ids=["bot", "terminal", "terminal-old-spelling", "no-ended-by", "empty", "unknown-channel"])
def test_the_outcome_of_switching_the_filter_off_names_the_channel_and_access_from_everywhere(ended_by, tail):
    rec = {"allow": ["203.0.113.7/32"], "was": ["198.51.100.9/32"], "now": ["198.51.100.9/32"],
           "seconds": 180, "by": BY}
    if ended_by is not None:
        rec["ended_by"] = ended_by
    assert notes.off_outcome(rec) == HEAD + tail + "\n\nВозвращён доступ со всех адресов"


@pytest.mark.parametrize("ended_by, tail", [
    ({"channel": "bot"}, "отмена из бота"),
    ({"channel": "ssh", "user": "admin"}, "отмена из SSH"),
    ({"channel": "SSH", "user": "admin"}, "отмена из SSH"),
    (None, "отмена"),
    ({}, "отмена"),
    ({"channel": "pigeon"}, "отмена"),
], ids=["bot", "terminal", "terminal-old-spelling", "no-ended-by", "empty", "unknown-channel"])
def test_an_explicit_rollback_names_the_channel_it_came_from(ended_by, tail):
    """Кто отменил, в записи не назван (итог записан прежним выпуском) или
    канал не из таблицы — «отмена» без «из …»: канал не выдумывается."""
    rec = {"allow": ["203.0.113.7/32"], "was": ["198.51.100.9/32"], "seconds": 180, "by": BY}
    if ended_by is not None:
        rec["ended_by"] = ended_by
    text = notes.trial_outcome(fwtrial.ROLLED, rec)
    assert text == HEAD + tail + "\n\nВозвращён список адресов:\n<code>198.51.100.9/32</code>"
    assert "не получено подтверждение" not in text and "отменены" not in text


def test_the_canceller_is_not_the_starter():
    """Начали из терминала, отменили кнопкой: в итоге — канал отменившего."""
    rec = {"allow": ["203.0.113.7/32"], "was": None, "seconds": 180, "by": BY, "ended_by": {"channel": "bot"}}
    assert notes.trial_outcome(fwtrial.ROLLED, rec) == HEAD + "отмена из бота\n\nВозвращён доступ со всех адресов"


@pytest.mark.parametrize("by, want", [(BY, "(SSH, user: admin)"), (OLD_BY, "(SSH, user: admin)"),
                                      ({"channel": "bot"}, "(бот)"), ({"channel": "x<y", "user": "u"}, "(x&lt;y, user: u)"),
                                      ({}, "")],
                         ids=["key", "old-spelling", "bot", "unknown-as-written", "nobody"])
def test_the_header_names_the_channel_by_the_table(by, want):
    """Ключ канала и прежнее написание дают один заголовок; канал не из
    таблицы остаётся как записан."""
    rec = {"allow": ["203.0.113.7/32"], "was": None, "seconds": 180, "by": by}
    head = notes.trial_started(rec).split("\n")[0]
    assert head == f"<b>Внесены изменения в список адресов, которым разрешён SSH-доступ к серверу{' ' + want if want else ''}</b>"
    done = notes.trial_outcome(fwtrial.CONFIRMED, rec).split("\n")[0]
    assert done == f"<b>Изменён список адресов, которым разрешён SSH-доступ к серверу{' ' + want if want else ''}</b>"


def test_the_channel_table_has_both_cases_for_every_channel():
    assert notes.CHANNELS == {"ssh": ("SSH", "SSH"), "bot": ("бот", "бота")}
    assert set(notes.CHANNELS) == {fwtrial.SSH, fwtrial.BOT}


def test_an_expired_trial_says_not_applied_without_confirmation():
    rec = {"allow": ["203.0.113.7/32"], "was": ["198.51.100.9/32"], "seconds": 180, "by": BY}
    text = notes.trial_outcome(fwtrial.EXPIRED, rec)
    assert "<b>не применены</b> — не получено подтверждение" in text
    assert "отменены" not in text and "отмена" not in text
    assert notes.trial_outcome(fwtrial.EXPIRED, {**rec, "ended_by": {"channel": "bot"}}) == text, \
        "истёкшая проверка — не отмена, кто бы ни закрыл её запись"


def test_toasts():
    assert notes.rollback_toast(fwtrial.ROLLED) == "Изменения отменены"
    for outcome in (fwtrial.CONFIRMED, fwtrial.EXPIRED, fwtrial.CUT, fwtrial.NONE):
        assert notes.rollback_toast(outcome) == "Проверка входа уже завершена"


def test_the_check_message_asks_to_verify_the_login_and_confirm():
    """Подтвердить теперь можно в любом канале — текст не должен отсылать «в
    тот же канал», и обязан напомнить проверить вход новым подключением."""
    text = notes.trial_started({"allow": ["203.0.113.7/32"], "was": None, "seconds": 180, "by": BY})
    assert "Проверь вход новым подключением и подтверди изменения, или они будут отменены через 3 минуты" in text, text
    assert "в том же канале" not in text
    assert notes.CONFIRM_BUTTON == "✅ Подтвердить"


def test_the_confirm_toast_names_what_happened():
    """Всплывашка «Подтвердить»: «не применены» — только если проверка кончилась
    без подтверждения (срок или чужая постановка), иначе человек решит, что
    фильтр включён."""
    assert notes.confirm_toast(fwtrial.CONFIRMED) == "Изменения подтверждены"
    assert notes.confirm_toast(fwtrial.EXPIRED) == "Изменения не применены"
    assert notes.confirm_toast(fwtrial.CUT) == "Изменения не применены"
    assert notes.confirm_toast(fwtrial.NONE) == "Проверка входа уже завершена"
    assert notes.confirm_toast(fwtrial.ROLLED) == "Проверка входа уже завершена", \
        "откатанную проверку кнопка «Подтвердить» назвала бы иначе"
