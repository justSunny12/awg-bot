"""Снимок списка события, которого нет, — эталоны на стенде над собранной ролью сервера: протух, вытеснен новыми
снимками чата, не было, записан в другом чате; снимок без экрана-источника у гостя. Снимки кладутся в хранилище бота
стенда прямо, как их кладут источники: что их пишет, проверяют эталоны источников.

Цена ошибки: человек по ссылке из старого сообщения видит пустоту или чужой список вместо слов, почему списка нет;
у гостя путь ведёт не на его главную.
"""
from __future__ import annotations

import itertools
from collections.abc import Sequence
from datetime import datetime, timedelta, timezone

import pytest

from awgbot.bot.lists import snapshot
from awgbot.bot.store import Db, snaps
from awgbot.render.rfaccess import add as rf_words
from tests5.bot.screens.kit import catalog
from tests5.bot.screens.kit import world_admin as A
from tests5.bot.screens.kit import world_people as P
from tests5.bot.screens.kit.checks import BOT_USERNAME
from tests5.bot.screens.kit.shots import Shot, WorldFn, stand, start, take
from tests5.bot.screens.kit.world import ADMIN, World
from tests5.bot.screens.test_admin_main import named_host  # noqa: F401 — фикстура
from tests5.bot.screens.test_holder_main import artyom

OTHER_CHAT = 999
ROWS = rf_words.snap_rows([(f"bad0{n}..ru", "chars") for n in range(3)])
_DB: list[Db] = []                     # хранилище бота стенда этого снимка: мир кладёт в него снимки


def _keep(w: World, chat: int, *, days: int = 0, count: int = 1) -> None:
    now: datetime = w.clock.now() - timedelta(days=days)
    for _ in range(count):
        assert snapshot.keep(_DB[-1], BOT_USERNAME, chat, rf_words.SNAP_TITLE, ROWS, "", now=now, tz=timezone.utc)


def _admin(*, chat: int = ADMIN, days: int = 0, count: int = 0) -> WorldFn:
    async def build(w: World) -> None:
        await A.base(w)
        await A.finish(w)
        if count:
            _keep(w, chat, days=days, count=count)
    return build


def _guest() -> WorldFn:
    held = artyom()

    async def build(w: World) -> None:
        await held(w)
        _keep(w, P.GUEST)
    return build


def _shot(sid: str, world: WorldFn, payload: str = "list-snap-snapkey001", *, role: str = "admin",
          me: int = ADMIN) -> Shot:
    return Shot(sid, role, (start(payload),), world, catalog.load(role)[sid][0], me=me, ready=(start(""),))


# у 4.2.0 под снимком гостя была «⬅️ В меню»: в 5.0.0 кнопок под снимком нет — его главная в пути и в панели
REMOVED = {
    "gst.snap.menu.press",
    # ссылка с «-n» под меню без итога — тот же показ, что у `adm.link.cl.new`
    "adm.snap.trace.plain",
    # правка отчёта, чей снимок вытеснил 51-й: стенду нужен «➕ Сайт» на паре ролей; правку ссылки при вытеснении
    # проверяют tests5/bot/test_msg_heal.py и test_hide_snaps.py
    "adm.snap.evict.edit",
}
SHOTS: Sequence[Shot] = (
    _shot("adm.snap.stale", _admin(days=31, count=1)),
    _shot("adm.snap.evicted", _admin(count=snaps.PER_CHAT + 1)),
    _shot("adm.snap.gone", _admin(), "list-snap-zzzzzzzzzz"),
    _shot("adm.snap.foreign", _admin(chat=OTHER_CHAT, count=1)),
    _shot("gst.snap.menu", _guest(), role="guest", me=P.GUEST),
)


@pytest.fixture
def keys(monkeypatch):
    """Ключи снимков по счёту, как в эталоне (`snapkey001`, …): случайный ключ эталон не сверит."""
    n = itertools.count(1)
    monkeypatch.setattr(snaps, "new_key", lambda: f"snapkey{next(n):03d}")


@pytest.mark.parametrize("shot", SHOTS, ids=[s.id for s in SHOTS])
async def test_a_snap_that_is_not_there_says_why(shot, keys, named_host, tmp_path, monkeypatch, sockdir):  # noqa: F811
    async with stand(tmp_path, monkeypatch, sockdir, zone=shot.zone) as s:
        _DB.append(s.bot.db)
        try:
            block = await take(shot, s)
        finally:
            _DB.pop()
    catalog.check(shot.role, {shot.id: block})
