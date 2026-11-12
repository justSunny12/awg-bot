"""Тема письма с критичным алертом по причине (domain/mailmix.py).

Без причины — прежняя тема запасного канала бота (Telegram не ответил), у всех
прежних вызовов. С причиной «шлюз без бота» — тема называет шлюз тем же именем,
каким он называет себя в уведомлениях (имя хоста), и о Telegram не говорит; тело
письма одно у обеих.

Цена ошибки: администратор шлюза без бота получает письмо «Telegram недоступен»
про шлюз, у которого Telegram нет вовсе, и ищет поломку, которой нет; прежняя
тема, сменившаяся у бота сервера, — правила почты администратора перестают её
ловить.
"""
from __future__ import annotations

import socket

import pytest

from awgbot.common import alertmail
from awgbot.domain import mailmix
from awgbot.infra import mail

pytestmark = pytest.mark.unit


@pytest.fixture()
def host(monkeypatch):
    monkeypatch.setattr(socket, "gethostname", lambda: "DUMMY-gw-host")


def test_without_a_reason_the_subject_is_the_former_one(host):
    subject, body = mailmix.alert_letter("<b>DUMMY</b> down")
    assert (subject, body) == mailmix.alert_letter("<b>DUMMY</b> down", why="")
    assert "Telegram" in subject and "DUMMY-gw-host" not in subject
    assert body.startswith("DUMMY down")


def test_the_no_bot_reason_names_the_gateway_and_keeps_the_body(host):
    base_subject, base_body = mailmix.alert_letter("<b>DUMMY</b> down")
    subject, body = mailmix.alert_letter("<b>DUMMY</b> down", why=alertmail.WHY_GW_NOBOT)
    assert subject != base_subject and "Telegram" not in subject
    assert subject.endswith(" DUMMY-gw-host") and subject.startswith("awg-bot: ")
    assert body.split("\n\n")[0] == base_body.split("\n\n")[0], "тело письма сменилось вместе с темой"


def test_an_empty_host_name_leaves_no_dangling_space(monkeypatch):
    monkeypatch.setattr(socket, "gethostname", lambda: "")
    subject, _ = mailmix.alert_letter("DUMMY", why=alertmail.WHY_GW_NOBOT)
    assert subject == subject.strip() and "Telegram" not in subject


def test_email_send_alert_passes_the_reason_and_former_calls_keep_the_subject(services, monkeypatch, host):
    subjects = []
    monkeypatch.setattr(mail, "send_mail", lambda acc, to, subject, body, **kw: subjects.append(subject))
    services.email_save("box@example.org", "DUMMY", "imap.example.org", 993, "smtp.example.org", 587)
    services.email_send_alert("<b>DUMMY</b>")
    services.email_send_alert("<b>DUMMY</b>", why=alertmail.WHY_GW_NOBOT)
    assert subjects == [mailmix.alert_letter("x")[0], mailmix.alert_letter("x", why=alertmail.WHY_GW_NOBOT)[0]]
