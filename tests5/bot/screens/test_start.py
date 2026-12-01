"""`/start` незнакомца — эталоны 4.2.0 на стенде над собранной ролью сервера: холодный старт, неверный код
приглашения и код друга (одни слова), ссылка на список — как холодный старт.

Цена ошибки: незнакомец по ссылке-приглашению с опечаткой или по чужой ссылке на список видит не подсказку
«отправь /code КОД», а тишину или чужой экран.
"""
from __future__ import annotations

import pytest

from tests5.bot.screens.kit import catalog
from tests5.bot.screens.kit.shots import Shot, stand, start, take

SHOTS = (
    Shot("cl.start.cold", "client", (start(""),), title="незнакомец: /start без кода"),
    Shot("cl.start.bad_code", "client", (start("CNOSUCHCODE1"),), title="незнакомец: неверный код"),
    Shot("cl.start.bad_friend_code", "client", (start("FNOSUCHCODE1"),), title="незнакомец: неверный код друга"),
    Shot("cl.start.list", "client", (start("list-gwnets-2"),),
         title="незнакомец по ссылке на список — как холодный старт"),
)


@pytest.mark.parametrize("shot", SHOTS, ids=[s.id for s in SHOTS])
async def test_the_stranger_sees_what_he_saw_in_the_previous_version(shot, tmp_path, monkeypatch, sockdir):
    async with stand(tmp_path, monkeypatch, sockdir) as s:
        block = await take(shot, s)
        assert s.agent.log.acts == ([] if shot.steps[0][1] in ("", "list-gwnets-2")
                                    else [(f"telegram:{shot.me}", "identity.claim", "failed")])
    catalog.check(shot.role, {shot.id: block})
