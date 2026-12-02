"""Сборка уведомления: текст шаблоном тройки, запасная строка, ссылки экранов с меткой «-n», звук из `quiet`."""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

import pytest

from awgbot.agent.notify.eventq.model import Digest, Group
from awgbot.bot.events import compose
from awgbot.bot.events.reads import Extras
from awgbot.proto.eventq import To
from awgbot.render import events as templates
from awgbot.render.events import Template, plain, ref
from tests5.bot.events._kit import event

UTC = timezone.utc
HREF = compose.screen_href("alpha_bot")


def _with(monkeypatch, fn) -> None:
    monkeypatch.setattr(templates, "find", lambda kind, variant, role: Template(kind, variant, role, fn))


@pytest.mark.parametrize("triple", templates.triples(), ids="·".join)
def test_every_triple_of_the_catalog_gives_a_text_without_marks(triple):
    kind, variant, role = triple
    note = compose.note(event(kind, variant, role), tz=UTC, href=HREF, extras=Extras())
    assert note.text and "data-ref" not in note.text
    assert note.text != templates.fallback(f"{kind}.{variant}" if variant else kind)
    assert len(plain(note.text)) <= 4096


def test_a_flaw_and_an_unknown_event_give_the_fallback_line():
    flawed = event("evt_backup_restore_done", flaw="fields")
    assert compose.note(flawed, tz=UTC, href=HREF, extras=Extras()).text == \
        templates.fallback("evt_backup_restore_done")
    unknown = event("evt_nothing_here", fields={})
    assert compose.note(unknown, tz=UTC, href=HREF, extras=Extras()).text == templates.fallback("evt_nothing_here")


def test_a_failing_template_gives_the_fallback_and_a_log_line_without_field_values(monkeypatch, caplog):
    def broken(s):
        raise ValueError(f"bad {s.get('label')}")
    _with(monkeypatch, broken)
    row = event("evt_backup_restore_done", fields={"label": "DUMMY-secret"})
    with caplog.at_level(logging.WARNING, logger="awgbot.bot.events"):
        note = compose.note(row, tz=UTC, href=HREF, extras=Extras())
    assert note.text == templates.fallback("evt_backup_restore_done")
    assert "evt_backup_restore_done" in caplog.text and "DUMMY" not in caplog.text


def test_screen_links_get_the_new_mark_and_chat_links_come_from_the_reads(monkeypatch):
    _with(monkeypatch, lambda s: ref("profile", 12, "p") + ref("drift", 3, "d") + ref("gateway_bot", 2, "g")
          + ref("server_bot", 0, "s"))
    extras = Extras(links={("gateway_bot", 2): "https://t.me/gw_two_bot"})
    text = compose.note(event("evt_backup_restore_done"), tz=UTC, href=HREF, extras=extras).text
    assert 'href="https://t.me/alpha_bot?start=cl-12-n"' in text
    assert 'href="https://t.me/alpha_bot?start=list-drift-3-n"' in text
    assert 'href="https://t.me/gw_two_bot"' in text
    assert text.endswith(">g</a>s")                       # бота сервера не прочли — метка текстом


def test_without_the_bot_name_screen_marks_stay_text(monkeypatch):
    _with(monkeypatch, lambda s: ref("slot", 1, "x"))
    assert compose.note(event("evt_backup_restore_done"), tz=UTC, href=compose.screen_href(""),
                        extras=Extras()).text == "x"


@pytest.mark.parametrize("quiet", [True, False])
def test_silence_is_the_quiet_flag_of_the_row_and_of_the_digest(quiet):
    assert compose.note(event("evt_backup_restore_done", quiet=quiet), tz=UTC, href=HREF,
                        extras=Extras()).silent is quiet
    assert compose.fallback(event("evt_backup_restore_done", quiet=quiet)).silent is quiet
    d = Digest(to=To(role="user"), groups=(Group("traffic", 2),), seqs=(1, 2), quiet=quiet)
    assert compose.digest(d, role="user").silent is quiet


def test_the_time_in_the_text_is_shown_in_the_given_zone(monkeypatch):
    moment = datetime(2026, 11, 5, 10, 0, tzinfo=UTC)
    _with(monkeypatch, lambda s: moment.astimezone(s.tz).strftime("%H:%M"))
    plus5 = timezone(timedelta(hours=5))
    assert compose.note(event("evt_backup_restore_done"), tz=plus5, href=HREF, extras=Extras()).text == "15:00"


def test_files_of_the_reads_make_a_documents_message_with_the_text_as_caption():
    note = compose.note(event("evt_backup_done"), tz=UTC, href=HREF, extras=Extras(files=(7, 8)))
    assert note.kind == "documents" and note.files == (7, 8) and note.text


def test_the_fallback_keeps_the_buttons_of_the_row():
    row = event("evt_softwareUpdate_available")
    assert compose.fallback(row).markup == compose.note(row, tz=UTC, href=HREF, extras=Extras()).markup
