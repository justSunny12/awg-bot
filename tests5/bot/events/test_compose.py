"""Сборка уведомления: текст шаблоном тройки, запасная строка, ссылки экранов с меткой «-n», звук из `quiet`."""
from __future__ import annotations

import logging
import dataclasses
from datetime import datetime, timedelta, timezone

import pytest

from awgbot.agent.notify.eventq.model import Digest, Group
from awgbot.bot.events import compose
from awgbot.bot.events.reads import Extras
from awgbot.proto.eventq import To
from awgbot.render import chat, regional, restore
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
    _with(monkeypatch, lambda s: ref("profile", 12, "p") + ref("drift", 3, "d") + ref("profile_tg", 2, "g")
          + ref("server_bot", 0, "s"))
    extras = Extras(links={("profile_tg", 2): "https://t.me/holder_handle"})
    text = compose.note(event("evt_backup_restore_done"), tz=UTC, href=HREF, extras=extras).text
    assert 'href="https://t.me/alpha_bot?start=cl-12-n"' in text
    assert 'href="https://t.me/alpha_bot?start=list-drift-3-n"' in text
    assert 'href="https://t.me/holder_handle"' in text
    assert text.endswith(">g</a>s")                       # бота сервера не прочли — метка текстом


def test_the_deploy_outcome_links_to_the_gateways_list():
    row = event("evt_regionalRouting_provision", "done", fields={})
    assert 'href="https://t.me/alpha_bot?start=gateways-n"' in _note(row).text
    bare = compose.note(row, tz=UTC, href=compose.screen_href(""), extras=Extras())
    assert isinstance(bare, compose.Note) and "<a" not in bare.text and plain(regional.PROVISIONED_NEXT) in bare.text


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
    assert compose.digest(d).silent is quiet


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


def _restored(n: int) -> dict:
    return {"at": "2026-11-05T12:00:00+03:00", "gateways": [], "labels": [], "cases": [],
            "lost_devices": [f"d{i}" for i in range(n)], "lost_profiles": [{"id": 0, "name": "P"}] * n,
            "lost_addresses": ["192.0.2.10"] * n}


def _note(row, **kw) -> compose.Note:
    out = compose.note(row, tz=UTC, href=HREF, extras=kw.pop("extras", Extras()), **kw)
    assert isinstance(out, compose.Note)
    return out


def test_the_report_tail_is_a_link_to_the_snapshot_in_the_text_and_no_button():
    more = "https://t.me/alpha_bot?start=list-snap-abcde12345"
    row = event("evt_backup_restore_done", fields=_restored(restore.LOST_SHOWN + 2))
    note = _note(row, more=more)
    assert 'href="https://t.me/alpha_bot?start=list-snap-abcde12345-n"' in note.text
    assert plain(restore._more(restore.LOST_SHOWN + 2)).removeprefix("… ") + "</a>" in note.text
    assert [[b.text for b in r] for r in note.markup.inline_keyboard] == [[chat.HIDE]]


def test_without_the_snapshot_the_tail_stays_text_and_within_the_limit_there_is_no_tail():
    plain_tail = _note(event("evt_backup_restore_done", fields=_restored(restore.LOST_SHOWN + 1))).text
    assert plain_tail.endswith(plain(restore._more(restore.LOST_SHOWN + 1)))
    assert "list-snap" not in plain_tail and "<a" not in plain_tail
    within = _note(event("evt_backup_restore_done", fields=_restored(restore.LOST_SHOWN)),
                   more="https://t.me/alpha_bot?start=list-snap-abcde12345").text
    assert plain_tail.splitlines()[:-1] == within.splitlines()
    assert "list-snap" not in within and "<a" not in within


def test_lost_backup_files_are_an_explicit_outcome_not_a_message():
    got = compose.note(event("evt_backup_done"), tz=UTC, href=HREF, extras=Extras(lost=True))
    assert got == compose.Lost("evt_backup_done")


def test_a_live_progress_message_without_actions_has_no_keyboard_and_its_end_has_hide():
    going = dataclasses.replace(event("evt_backup_restore_done", actions=()), live="fleet:1")
    assert _note(going).markup is None and compose.fallback(going).markup is None
    done = dataclasses.replace(going, live_end=True)
    assert [[b.text for b in r] for r in _note(done).markup.inline_keyboard] == [[chat.HIDE]]


def test_a_flaw_and_unreadable_fields_are_logged_by_name_and_code_without_values(caplog):
    flawed = event("evt_backup_restore_done", fields={"label": "DUMMY-secret"}, flaw="fields")
    broken = dataclasses.replace(event("evt_backup_restore_done"), fields='["DUMMY-secret"]')
    with caplog.at_level(logging.WARNING, logger="awgbot.bot.events"):
        _note(flawed)
        _note(broken)
    lines = [r.getMessage() for r in caplog.records]
    assert len(lines) == 2 and all("evt_backup_restore_done" in x for x in lines) and "fields" in lines[0]
    assert "DUMMY" not in caplog.text
