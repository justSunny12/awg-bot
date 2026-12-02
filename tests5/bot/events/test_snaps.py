"""Снимок не вставших устройств для хвоста «и ещё N» отчёта о восстановлении: только сверх показанных в тексте,
только с именем бота; строки — те же, что в тексте; ссылки профиля в снимке — без метки «-n»."""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

from awgbot.bot import links as screen_links
from awgbot.bot.events import compose, snaps
from awgbot.bot.events.reads import Extras
from awgbot.bot.store import open_store
from awgbot.bot.store import snaps as store
from awgbot.render import links, restore
from tests5.bot.events._kit import event

UTC = timezone.utc
NOW = datetime(2026, 11, 5, 12, 0, tzinfo=UTC)
CHAT = 77
BOT = "alpha_bot"
KIND = "evt_backup_restore_done"


@pytest.fixture
def db(tmp_path):
    d = open_store(tmp_path / "ui")
    yield d
    d.close()


def _fields(n: int) -> dict:
    # у чётных — профиль с номером (ссылка на карточку), у нечётных — без номера (имя текстом)
    return {"at": "2026-11-05T12:00:00+03:00", "gateways": [], "labels": [], "cases": [],
            "lost_devices": [f"d{i}" for i in range(n)],
            "lost_profiles": [{"id": 12 + i if i % 2 == 0 else 0, "name": f"P{i}"} for i in range(n)],
            "lost_addresses": [f"192.0.2.{10 + i}" for i in range(n)]}


def _keep(db, n: int, username: str = BOT, kind: str = KIND) -> str:
    return snaps.lost_rows(db, username, kind, _fields(n), CHAT, href=compose.screen_href(username), now=NOW, tz=UTC)


def _rows(db, url: str) -> tuple[str, ...]:
    param = url.rsplit("?start=", 1)[1]
    found = links.parse(param)
    assert found is not None and found.key
    snap = store.get(db, found.key, CHAT, now=NOW)
    assert isinstance(snap, store.Snap)
    return snap.rows


def test_a_snapshot_only_beyond_the_rows_shown_in_the_text(db):
    assert _keep(db, restore.LOST_SHOWN) == ""
    url = _keep(db, restore.LOST_SHOWN + 1)
    assert url.startswith(f"https://t.me/{BOT}?start=") and not url.endswith("-n")


def test_no_bot_name_or_another_event_gives_no_snapshot(db):
    assert _keep(db, restore.LOST_SHOWN + 3, username="") == ""
    assert _keep(db, restore.LOST_SHOWN + 3, kind="evt_backup_done") == ""


def test_the_snapshot_rows_are_the_rows_of_the_report(db):
    n = restore.LOST_SHOWN + 2
    rows = _rows(db, _keep(db, n))
    text = compose.note(event(KIND, fields=_fields(n)), tz=UTC, href=compose.screen_href(BOT), extras=Extras())
    assert isinstance(text, compose.Note)
    for i in range(n):
        assert f"«d{i}»" in rows[i] and f"<code>192.0.2.{10 + i}</code>" in rows[i]
    # в тексте уведомления те же строки, только ссылки профиля с меткой «-n»
    assert all(screen_links.mark_new(row) in text.text for row in rows[:restore.LOST_SHOWN])
    assert not any(screen_links.mark_new(row) in text.text for row in rows[restore.LOST_SHOWN:])


def test_profile_links_in_the_snapshot_lead_to_the_card_without_the_new_mark(db):
    rows = _rows(db, _keep(db, restore.LOST_SHOWN + 2))
    assert f'href="https://t.me/{BOT}?start=cl-12"' in rows[0]
    assert "<a " not in rows[1] and "P1" in rows[1]
    assert not any("-n\"" in r for r in rows)
