"""Письмо по событию у шлюза: сборка роли называет почтальону очереди и модулю почты поставщика слов писем.

Цена ошибки: без поставщика первое же письмо события на шлюзе (у шлюза с неработающим ботом — основной канал) падает
на сборке темы, событие остаётся в очереди без письма.
"""
from __future__ import annotations

from typing import Any

from awgbot.render.mail import WORDS

from ._make import assemble


def test_gateway_event_letter_is_built_and_sent_by_the_assembled_mailer(tmp_path, monkeypatch):
    rig = assemble(tmp_path, monkeypatch)
    place = next(p for p in rig.places if p.label == "notify.eventq.mailer")
    mailer = place.get()
    sent: list[tuple[Any, ...]] = []
    # аварии на e-mail включены, ящик и выход наружу — есть: так письмо доходит до слов, а не останавливается раньше
    monkeypatch.setattr(mailer._api, "fallback_on", lambda: True)
    monkeypatch.setattr(mailer._api, "box", lambda: object())
    monkeypatch.setattr(mailer._api, "send", lambda *a: sent.append(a) or True)
    monkeypatch.setattr(mailer._egress.get(), "ready", lambda: True)
    assert mailer.alert("событие шлюза", "2026-01-15T12:00:00+03:00") is True
    kind, subject, body, files = sent[0]
    assert (kind, subject, files) == ("alert", WORDS.alert_subject(), [])
    assert body == WORDS.alert_body("событие шлюза", "2026-01-15T12:00:00+03:00")
    assert mailer._words is WORDS
