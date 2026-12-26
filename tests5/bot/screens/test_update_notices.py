"""Уведомления об обновлении — эталоны на стенде над собранной ролью сервера: доступна новая версия, итог самообновления
(встало и не встало), догон шлюза (удался, повтор по сроку, повторов больше нет), шлюз вслед за сервером AWG, откат
сторожем. Вид каждого — только слова и кнопки строки очереди, поэтому событие выпускает сам стенд, как его выпустил бы
модуль обновлений, а доставку делает цикл событий бота; шлюз в словах — ссылкой на карточку слота, самого шлюза для
этого не нужно.

Цена ошибки: администратор не видит, что вышла новая версия и что в ней, принимает невставшее обновление за
вставшее или ищет «🔁 Повторить» там, где её нет.
"""
from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

import pytest

from awgbot.proto import events as ev
from tests5.bot.screens.kit import catalog
from tests5.bot.screens.kit import world_admin as A
from tests5.bot.screens.kit.shots import Shot, call, stand, start, take
from tests5.bot.screens.kit.world import ADMIN, World
from tests5.bot.screens.test_admin_main import named_host  # noqa: F401 — фикстура

Build = Callable[[World], Awaitable[None]]
TARGET, NOW = "1.3.0", "1.2.3"
CHANGES = "- исправлено одно\n- добавлено другое"
SLOT = {"id": 2, "name": "Pi4"}
PLACE = {"slot": SLOT, "label": "офис", "version": TARGET}


async def _world(w: World) -> None:
    await A.base(w)
    await A.finish(w)


def _emit(kind: str, variant: str = "", **fields: Any) -> Build:
    """Событие модуля обновлений — в очередь роли, как его выпускает такт или шаг старта."""
    async def run(w: World) -> None:
        w.agent.rig.queue.emitter.emit(kind, variant, fields)
    return run


def _shot(sid: str, title: str, run: Build) -> Shot:
    return Shot(sid, "admin", (call(title, run),), _world, catalog.load("admin")[sid][0], me=ADMIN, ready=(start(""),))


ADDED: set[str] = set()
REMOVED: set[str] = set()
SHOTS = (
    _shot("adm.ev.upd_available", "такт проверки выпусков",
          _emit(ev.evt_softwareUpdate_available, version=TARGET, installed=NOW, body=CHANGES)),
    _shot("adm.ev.upd_done", "старт после самообновления",
          _emit(ev.evt_softwareUpdate_applied, version=TARGET, body=CHANGES)),
    _shot("adm.ev.upd_failed", "старт после самообновления",
          _emit(ev.evt_softwareUpdate_not_applied, version=TARGET, installed=NOW)),
    _shot("adm.ev.fleet.catchup", "шлюз вышел на связь", _emit(ev.evt_gateway_caught_up, **PLACE)),
    _shot("adm.ev.fleet.catchup_failed", "шлюз вышел на связь",
          _emit(ev.evt_gateway_catchup_failed, "retry", **PLACE, reason="gateway", code="fetch", tries=1)),
    _shot("adm.ev.fleet.catchup_given_up", "шлюз вышел на связь",
          _emit(ev.evt_gateway_catchup_failed, "final", **PLACE, reason="gateway", code="fetch", tries=4)),
    _shot("adm.ev.fleet.followed_up", "сервер AWG обновили мимо кнопки", _emit(ev.evt_gateway_followed, "up", **PLACE)),
    # вне хода: откат сторожем посреди хода говорит ещё и живое сообщение хода — его вид у эталонов хода
    _shot("adm.ev.fleet.server_rolled_back", "старт после отката сторожем",
          _emit(ev.evt_softwareUpdate_rolled_back, version=TARGET, prev=NOW, window=600,
                mark="2026-11-05T14:00:00+03:00")),
)


@pytest.mark.parametrize("shot", SHOTS, ids=[s.id for s in SHOTS])
async def test_update_notices_are_what_the_admin_sees(shot, named_host, tmp_path, monkeypatch, sockdir):  # noqa: F811
    async with stand(tmp_path, monkeypatch, sockdir, zone=shot.zone) as s:
        block = await take(shot, s)
    catalog.check(shot.role, {shot.id: block})
