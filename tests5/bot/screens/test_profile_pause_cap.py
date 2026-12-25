"""Строка счёта паузы в карточке при выключенном и включённом накоплении ежемесячной подписки — на стенде над собранной
ролью сервера, настройка — операцией агента. Накопление выключено: пустой счёт — строки нет, оставшийся — одно
число; включили — у того же профиля, без пересоздания, снова «счёт из потолка» (потолок считается от настройки при
каждом чтении); выключили обратно — снова одно число. Годовая подписка от месячной настройки не зависит.

Цена ошибки: администратор видит «0 из 0» и «(максимум … — 0)», как будто счёт сломан, или после включения
накопления у старых профилей потолок остаётся нулём.
"""
from __future__ import annotations

import re

from awgbot.agent.settings import api as settings_api
from awgbot.agent.subscription import api as subscription_api
from awgbot.agent.subscription.model import Sub
from awgbot.render.profiles import card as card_words

from tests5.bot.screens.kit import world_people as P
from tests5.bot.screens.kit import world_profiles as WP
from tests5.bot.screens.kit.shots import Shot, Stand, press, stand, start, take
from tests5.bot.screens.kit.world import ADMIN, World

MONTHLY = "pause.monthly_pause_days"
FRESH_TG = 2101


async def _sub(w: World, n: int) -> Sub:
    got: Sub = await w.wire(w.admin, subscription_api.Api, "subscription", "get", n)
    return got


async def _monthly(w: World, days: int) -> None:
    await w.wire(w.admin, settings_api.Api, "settings", "set", MONTHLY, str(days))


async def _pause_lines(s: Stand, n: int, step: int) -> list[str]:
    block = await take(Shot(f"adm.cl.pause.{step}", "admin", (press(f"c:open:{n}"),), me=ADMIN, ready=(start(""),)),
                       s)
    return re.findall(rf"<td>{card_words.PAUSE}</td><td[^>]*>(.*?)</td>", block)


async def test_the_pause_count_of_a_monthly_subscription_follows_the_setting(tmp_path, monkeypatch, sockdir):
    async with stand(tmp_path, monkeypatch, sockdir) as s:
        w = s.world
        await WP.people(w)
        while (await _sub(w, WP.BR)).pause_balance < 4:
            await w.wire(w.admin, subscription_api.Api, "subscription", "extend", WP.BR, "month", True, False)
        assert (await _sub(w, WP.BR)).pause_balance == 4
        year = await _pause_lines(s, WP.KS, 0)
        year_balance = (await _sub(w, WP.KS)).pause_balance
        assert len(year) == 1 and year[0] != card_words.pause_value(year_balance, 0, "year", lifting=False)

        await _monthly(w, 0)
        fresh = await P.owner(w, "Вера", FRESH_TG, kind="month")
        got = await _sub(w, fresh)
        assert got.pause_balance == 0 and got.end is not None
        assert await _pause_lines(s, fresh, 1) == []
        assert await _pause_lines(s, WP.BR, 2) == [card_words.pause_value(4, 0, "month", lifting=False)]
        assert await _pause_lines(s, WP.KS, 3) == year

        await _monthly(w, 2)
        assert await _pause_lines(s, WP.BR, 4) == [card_words.pause_value(4, 24, "month", lifting=False)]

        await _monthly(w, 0)
        assert await _pause_lines(s, WP.BR, 5) == [card_words.pause_value(4, 0, "month", lifting=False)]
        assert await _pause_lines(s, WP.KS, 6) == year
