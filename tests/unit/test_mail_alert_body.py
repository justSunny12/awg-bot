"""Тело письма с критичным алертом (domain/mailmix.py): разметка и момент постановки.

После снятия тегов Telegram сущности HTML раскрыты — человек видит знаки, а не
коды. Письмо, ушедшее не с первой попытки, несёт последней строкой момент
постановки в очередь (формат дат письма — с годом); без момента тело прежнее
байт в байт; момент, который не разобрать, строки не даёт. Момент доходит до
тела и через `email_send_alert`.

Цена ошибки: «&lt;файл&gt;» и «&amp;» в письме вместо знаков — команда из письма не
копируется; письмо из очереди, подписанное только моментом отправки, — человек
принимает беду суточной давности за свежую.
"""
from __future__ import annotations

from datetime import timezone

import pytest

from awgbot.domain import mailmix
from awgbot.infra import mail
from awgbot.util import timeutil

pytestmark = pytest.mark.unit

AT = "2026-11-10T07:05:00+03:00"
STAMP = "DUMMY-stamp"


@pytest.fixture(autouse=True)
def _stamp(monkeypatch):
    monkeypatch.setattr(mailmix, "_stamp", lambda: STAMP)


@pytest.mark.parametrize("raw, plain", [
    ("<code>sudo awg-bot restore &lt;file&gt;</code>", "sudo awg-bot restore <file>"),
    ("DUMMY &amp; DUMMY", "DUMMY & DUMMY"),
    ("&quot;DUMMY&quot; &#39;x&#39;", "\"DUMMY\" 'x'"),
    ("<b>a</b> &lt;b&gt;not a tag&lt;/b&gt;", "a <b>not a tag</b>"),
])
def test_entities_are_shown_as_characters(raw, plain):
    _, body = mailmix.alert_letter(raw)
    assert body == f"{plain}\n\n{STAMP}"


def test_without_a_queue_moment_the_body_is_the_former_one():
    assert mailmix.alert_letter("<b>DUMMY</b>")[1] == f"DUMMY\n\n{STAMP}"
    assert mailmix.alert_letter("<b>DUMMY</b>", queued="")[1] == f"DUMMY\n\n{STAMP}"


def test_the_queue_moment_is_one_last_line_after_the_former_body():
    base = mailmix.alert_letter("<b>DUMMY</b>")[1]
    body = mailmix.alert_letter("<b>DUMMY</b>", queued=AT)[1]
    assert body.startswith(base + "\n") and body.count("\n") == base.count("\n") + 1
    last = body.rsplit("\n", 1)[1]
    assert last.endswith(timeutil.fmt_dt_ui(timeutil.parse_iso(AT), year=True)), last
    assert not last.endswith("."), "строка письма с точкой в конце"


def test_the_queue_moment_is_shown_in_the_display_zone():
    moment = timeutil.parse_iso(AT).astimezone(timezone.utc)
    same = mailmix.alert_letter("x", queued=moment.isoformat())[1]
    assert same == mailmix.alert_letter("x", queued=AT)[1], "один момент в разных поясах записи — разные строки"


@pytest.mark.parametrize("bad", ["garbage", "2026-13-40"])
def test_an_unreadable_moment_gives_no_line(bad):
    assert mailmix.alert_letter("x", queued=bad)[1] == mailmix.alert_letter("x")[1]


def test_send_alert_puts_the_moment_into_the_letter(services, monkeypatch):
    bodies = []
    monkeypatch.setattr(mail, "send_mail", lambda acc, to, subject, body, **kw: bodies.append(body))
    services.email_save("box@example.org", "DUMMY", "imap.example.org", 993, "smtp.example.org", 587)
    services.email_send_alert("<b>DUMMY</b> &amp;")
    services.email_send_alert("<b>DUMMY</b> &amp;", queued=AT)
    assert bodies == [mailmix.alert_letter("<b>DUMMY</b> &amp;")[1],
                      mailmix.alert_letter("<b>DUMMY</b> &amp;", queued=AT)[1]]
    assert bodies[0].startswith("DUMMY &\n")
