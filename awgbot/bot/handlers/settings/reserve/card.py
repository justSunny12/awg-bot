"""card.py — раздел «🛟 Резерв» и «🌐 DNS-запись» прежней сборкой — вне события (в событии их рисует
реестр над агентом, bot/screens/reserve): экран без пары (Т-Р1), карточка резерва (Т-Р9), запись DNS
(Т-Р16).

Кнопки раздела — над агентом, регистрация — импортом в конце файла на прежнем месте: тумблеры
готовности и «Шлюзы для резерва», рычаг возврата (toggles), показ, письмо и смена аварийного кода
(codes), «🗑 Удалить резерв» (unpairing), экран роли «🛰 Для «…»», «🆘 Аварийный код», вопрос смены кода
и «✏️ Ввести код» (views)."""
from __future__ import annotations

import logging

from awgbot.bot.handlers.common import call
from awgbot.bot.keyboards import reserve as rkb
from awgbot.bot.texts.reserve import section as st_t

log = logging.getLogger("awgbot.handlers.settings")


async def reserve_screen(services):
    """(text, markup) раздела: без пары — Т-Р1, с парой — карточка Т-Р9."""
    if await call(services.reserve_paired):
        d = await call(services.reserve_card_data)
        return st_t.card_text(d, getattr(services, "bot_username", "") or ""), rkb.card(ready=d["ready"], rf_on=d["rf_on"], has_gateway=d["has_gateway"],
                                           ret_immediate=d["ret_immediate"], name=(d.get("peer") or {}).get("name") or "резерв",
                                           can_move=not d.get("move_why"), can_evict=not d.get("evict_why"),
                                           can_return=await call(services.reserve_can_return),
                                           self_admin=bool(d.get("self_admin")), can_force=not d.get("force_why"),
                                           pult=bool(d.get("pult")), can_rearm=bool(d.get("in_rearm")))
    d = await call(services.reserve_section_data)
    return st_t.section_text(d), rkb.section(d["ready"], invite_live=bool(d["invite_live"]), accepting=bool(d["accepting"]))


async def dns_screen(services):
    """(text, markup) «🌐 DNS-запись»."""
    d = await call(services.reserve_dns_screen_data)
    return st_t.dns_text(d), rkb.dns(provider_label=d.get("provider_label") or "вручную", has_name=bool(d.get("name")),
                                     manual=d.get("provider") == "manual")


# кнопки раздела над агентом: регистрация на этом месте, в прежнем порядке
from . import toggles as _toggles  # noqa: E402,F401
from . import codes as _codes  # noqa: E402,F401
from . import unpairing as _unpairing  # noqa: E402,F401
from . import views as _views  # noqa: E402,F401
