"""Списки переезда под «🔧 Сервис» — эталоны на стенде над собранной ролью сервера: кто ещё не переехал, кто успел
переехать до отмены, кто потеряет связь при завершении — и ссылка на этот список, когда переезд уже не идёт. Переезд
включает и отменяет сам администратор операцией, как из чата.

Цена ошибки: администратор завершает переезд, не узнав, кто потеряет связь; ссылка из подтверждения ведёт на главную.
"""
from __future__ import annotations

import pytest

from awgbot.agent.migration import api as migration_api
from tests5.bot.screens.kit import catalog
from tests5.bot.screens.kit import world as W
from tests5.bot.screens.kit import world_admin as A
from tests5.bot.screens.kit.shots import Shot, WorldFn, press, stand, start, take
from tests5.bot.screens.kit.world import ADMIN, World
from tests5.bot.screens.test_admin_main import named_host  # noqa: F401 — фикстура
from tests5.bot.screens.test_settings import held, host


async def cancelled(w: World) -> None:
    """Переезд отменён, когда телефон Ксюши уже подключился к своему двойнику."""
    host(w)
    await A.people(w)
    await A.migration(w)
    await w.wire(w.admin, migration_api.Api, "migration", "cancel")
    await A.finish(w)
    await W.seen(w, w.admin, "Admin")


def _shot(sid: str, step: tuple, world: WorldFn, title: str, *, ready: tuple = (start(""),)) -> Shot:
    return Shot(sid, "admin", (step,), world, title, me=ADMIN, ready=ready)


SHOTS = (
    _shot("adm.set.mig.pending", press("set:mig:do:pending:"), held(moving=True), "кто ещё не переехал — двери в карточки"),
    _shot("adm.set.mig.orphans", press("set:mig:do:orphans:"), cancelled, "успели переехать до отмены — без дверей"),
    _shot("adm.list.migdrop", start("list-migdrop"), held(moving=True), "кто потеряет связь — ссылкой, на месте меню"),
    _shot("adm.list.migdrop.idle", start("list-migdrop"), held(), "кто потеряет связь — ссылкой, а переезд не идёт",
          ready=()),
)
REMOVED = {
    # одна строка — без листания: adm.set.mig.pending, adm.set.mig.orphans; 25 строк в 5.0.0 листаются тем же
    # правилом, что и 61 (больше двенадцати — по десять: вид adm.paged.pending.61, adm.paged.orphans.61), граница —
    # tests5/bot/test_table_pages.py
    "adm.paged.pending.1", "adm.paged.pending.25", "adm.paged.orphans.1", "adm.paged.orphans.25",
    # «⬅️ Назад» больше нет: шаг пути «Сервис» — adm.set.svc.running
    "adm.paged.pending.61.back",
}


@pytest.mark.parametrize("shot", SHOTS, ids=[s.id for s in SHOTS])
async def test_the_move_lists_are_what_the_admin_sees(shot, named_host, tmp_path, monkeypatch, sockdir):  # noqa: F811
    async with stand(tmp_path, monkeypatch, sockdir, zone=shot.zone) as s:
        block = await take(shot, s)
    catalog.check(shot.role, {shot.id: block})
