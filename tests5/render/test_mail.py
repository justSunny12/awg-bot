"""Слова писем: пробное письмо, письмо по событию, ответ на письмо с кодом, письмо с копией.

Перенесённые слова сверяются со словами выпуска 4.2.0 (тег `v4.2.0`: `domain/mailmix.py`,
`infra/email_resume.py`, `domain/notices/backup.py`, `domain/services/backups.py`) — кроме момента,
который прежний выпуск брал с часов процесса: у поставщика часов нет, момент — только переданный.

Цена ошибки: письмо по событию у шлюза без бота говорит о Telegram, которого нет; момент события в
отложенном письме пропадает или показан не тем; тема копии длиннее предела ящика; письмо с копией
расходится с подписью копии в чате или несёт разметку в простом тексте.
"""
from __future__ import annotations

from datetime import timedelta, timezone

import pytest

from awgbot.agent.backups import _words as backups_words
from awgbot.agent.backups.model import Caption, EventWhy, GatewayRef, Made, Offline
from awgbot.agent.notify.mail import _words as mail_words
from awgbot.agent.subscription import _words as subscription_words
from awgbot.proto import events as ev
from awgbot.render import events
from awgbot.render.events import plain
from awgbot.render.mail import SUBJECT_MAX, WORDS, Letters

# слова выпуска 4.2.0, как они стояли в коде тега
V420_PROBE_SUBJECT = "awg-bot: тестовое письмо"
V420_PROBE_BODY_HEAD = "Почтовый канал бота работает."          # дальше в 4.2.0 — момент отправки с часов
V420_ALERT_SUBJECT = "awg-bot: критичный алерт (Telegram недоступен)"
V420_RESUMED = ("Доступ восстановлен", "Код принят, доступ восстановлен.")
V420_COPY_BODY = ("Резервная копия сервера AWG во вложении — вместе с шлюзами. Восстановить: пришли файл боту "
                  "сервера AWG или выполни на сервере sudo awg-bot restore <файл>")
V420_COPY_HEAD = "💾 Резервная копия сервера AWG от "

AT = "2026-11-15T12:00:00+03:00"
TZ = timezone(timedelta(hours=3))


def _made(gateways=(), offline=(), why=(), partial=False, at=AT) -> Made:
    return Made(names=["awg-backup.tar.gpg"], partial=partial, made_at=at,
                caption=Caption(gateways=list(gateways), offline=list(offline), why=list(why)))


def test_one_object_serves_all_three_contracts():
    """Сборка называет один поставщик трём модулям — он подходит под каждый договор."""
    a: mail_words.Words = WORDS
    b: subscription_words.Words = WORDS
    c: backups_words.Words = WORDS
    assert isinstance(WORDS, Letters) and a is b is c


def test_probe_letter_is_the_old_letter_without_the_clock():
    subject, body = WORDS.probe_letter()
    assert subject == V420_PROBE_SUBJECT
    assert body == V420_PROBE_BODY_HEAD


@pytest.mark.parametrize("nobot", [False, True])
def test_alert_subject_is_short_and_says_telegram_only_with_a_bot(nobot):
    subject = WORDS.alert_subject(nobot)
    assert subject and len(subject) <= SUBJECT_MAX
    if nobot:
        assert "Telegram" not in subject and subject != V420_ALERT_SUBJECT
    else:
        assert subject == V420_ALERT_SUBJECT


def test_alert_body_sent_at_once_is_the_event_text_as_is():
    text = "🚨 Линк до сервера AWG мёртв <не разметка> & прочее"
    assert WORDS.alert_body(text, "") == text


@pytest.mark.parametrize("queued_at, stamp", [
    ("2026-01-15T12:00:00+03:00", "15.01.26 12:00 (UTC+3)"),
    ("2026-01-15T12:00:00+05:00", "15.01.26 12:00 (UTC+5)"),
    ("2026-01-15T12:00:00", "15.01.26 12:00 (UTC+3)"),         # без смещения — пояс хранения
])
def test_alert_body_queued_says_when_the_event_was(queued_at, stamp):
    assert WORDS.alert_body("событие", queued_at) == "событие\n\n" + stamp


def test_alert_body_unreadable_moment_drops_the_line_not_the_letter():
    assert WORDS.alert_body("событие", "вчера") == "событие"


def test_resumed_letter_is_the_old_reply():
    assert WORDS.resumed_letter() == V420_RESUMED


@pytest.mark.parametrize("zone, shown", [
    ("Europe/Moscow", "15.11.26 12:00 (UTC+3)"),
    ("Asia/Yekaterinburg", "15.11.26 14:00 (UTC+5)"),
    ("UTC+5:30", "15.11.26 14:30 (UTC+5:30)"),
    ("Нет/Такого", "15.11.26 12:00 (UTC+3)"),                   # не разобрать — пояс хранения
])
def test_copy_letter_without_gateways_is_the_old_letter(zone, shown):
    subject, body = WORDS.copy_letter(_made(), zone)
    assert subject == V420_COPY_HEAD + shown
    assert body == V420_COPY_BODY


def _event_fields(made: Made) -> dict:
    """Поля события копии из того же `Made` — как их кладёт модуль копий."""
    cap = made.caption
    return {"at": made.made_at, "names": made.names, "mailed": False,
            "gateways": [{"id": g.slot, "name": g.name} for g in cap.gateways],
            "labels": [g.label for g in cap.gateways],
            "offline": [{"id": o.gateway.slot, "name": o.gateway.name} for o in cap.offline],
            "offline_seen": [o.seen for o in cap.offline], "offline_keep": [o.keep_at for o in cap.offline],
            "why": [w.kind for w in cap.why],
            "why_slots": [{"id": w.gateway.slot, "name": w.gateway.name} if w.gateway else None for w in cap.why],
            "why_labels": [w.gateway.label if w.gateway else "" for w in cap.why]}


@pytest.mark.parametrize("partial", [False, True])
def test_copy_letter_is_the_chat_caption_plus_how_to_restore(partial):
    """Тема и опись шлюзов письма — те же слова, что подпись копии в чате (шаблон события копии)."""
    dacha = GatewayRef(slot=3, name="Дача", label="север")
    lake = GatewayRef(slot=5, name="Озеро <1>", label="")
    made = _made(gateways=[dacha, lake],
                 offline=[Offline(gateway=lake, seen="2026-11-10T09:00:00+03:00", keep_at="2026-11-09T18:00:00+03:00")],
                 why=[EventWhy(kind="rekey", gateway=dacha)], partial=partial)
    kind = ev.evt_backup_partial if partial else ev.evt_backup_done
    tmpl = events.find(kind, "", "admin")
    assert tmpl is not None
    chat = plain(tmpl.marked(_event_fields(made), TZ))
    subject, body = WORDS.copy_letter(made, "Europe/Moscow")
    head, _, rest = chat.partition("\n")
    assert subject == head and subject.startswith(V420_COPY_HEAD)
    assert body == V420_COPY_BODY + "\n\n" + rest
    assert "Озеро <1>" in rest and "<a" not in body and "<b>" not in body and "&lt;" not in body


def test_copy_letter_names_a_removed_gateway_without_its_slot():
    gone = GatewayRef(slot=4, name="", label="", live=False)
    here = GatewayRef(slot=4, name="", label="")
    _, body_gone = WORDS.copy_letter(_made(gateways=[gone]), "UTC")
    _, body_here = WORDS.copy_letter(_made(gateways=[here]), "UTC")
    assert "«шлюз»" in body_gone and "«шлюз 4»" in body_here


def test_copy_letter_subject_never_exceeds_the_limit():
    long = GatewayRef(slot=2, name="Ш" * 64, label="п" * 64)
    subject, _ = WORDS.copy_letter(_made(gateways=[long], why=[EventWhy(kind="replace", gateway=long)]), "UTC")
    assert 0 < len(subject) <= SUBJECT_MAX


def test_copy_letter_with_an_unreadable_moment_still_gives_a_letter():
    subject, body = WORDS.copy_letter(_made(at="не момент"), "UTC")
    assert subject.startswith(V420_COPY_HEAD) and body == V420_COPY_BODY
