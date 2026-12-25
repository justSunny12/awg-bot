"""Список профилей администратора — эталоны 4.2.0 на стенде над собранной ролью сервера: число и «онлайн N» без
профиля администратора и держателей, значки по приоритету (блок, пауза, истёкшая подписка, приглашение, на связи),
пустой список словами, листание.

Цена ошибки: администратор видит в списке себя или чужих держателей, считает «на связи» не тех, не видит
закрытого или истёкшего профиля, или вторая страница списка теряет профили.
"""
from __future__ import annotations

import pytest

from tests5.bot.screens.kit import catalog
from tests5.bot.screens.kit import world_profiles as WP
from tests5.bot.screens.kit.shots import Shot, press, stand, start, take
from tests5.bot.screens.kit.world import ADMIN

OPEN = press("m:clients")

SHOTS = (
    Shot("adm.clients", "admin", (OPEN,), WP.people, "профили", me=ADMIN, ready=(start(""),)),
    Shot("adm.clients.empty", "admin", (OPEN,), WP.quiet, "профилей нет", me=ADMIN, ready=(start(""),)),
    Shot("adm.clients.states", "admin", (OPEN,), WP.ks_blocked, "значки: блок, ожидание, онлайн", me=ADMIN,
         ready=(start(""),)),
    Shot("adm.clients.page2", "admin", (OPEN, press("pg|clients|0|1|m:clients")), WP.many_clients,
         "двенадцать профилей — ещё без страниц", me=ADMIN, ready=(start(""),)),
    Shot("adm.clients.icons", "admin", (OPEN,), WP.clients_icons, "значки: истёкший онлайн, пауза, блок поверх паузы",
         me=ADMIN, ready=(start(""),)),
)


@pytest.mark.parametrize("shot", SHOTS, ids=[s.id for s in SHOTS])
async def test_the_profile_list_is_what_the_admin_saw_in_the_previous_version(shot, tmp_path, monkeypatch, sockdir):
    async with stand(tmp_path, monkeypatch, sockdir, zone=shot.zone) as s:
        block = await take(shot, s)
    catalog.check(shot.role, {shot.id: block})
