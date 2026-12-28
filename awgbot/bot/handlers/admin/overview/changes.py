"""changes.py — что нового в доступной версии: открывается с версии на главной (`/start changes`). Цель и её список
изменений — `updates.plan`; цели уже нет (обновились, выпуск отозван) — экрана нет, вызывающий покажет главную.
Обновление — тем же вопросом, что в «Обновлениях»."""
from __future__ import annotations

from typing import Any, Final

from aiogram.types import InlineKeyboardMarkup

from awgbot.agent.settings import api as settings_api
from awgbot.agent.settings.model import Value
from awgbot.agent.updates import api as updates_api
from awgbot.agent.updates.model import REPO, Installed, Plan
from awgbot.bot import screens, ui
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import UpdateCB
from awgbot.bot.keyboards.bar import bar, steps
from awgbot.bot.middleware import ADMIN
from awgbot.proto.errors import RemoteError
from awgbot.render.overview import changes as words
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.fit import Step

KIND: Final = "changes"


async def _screen(ref: int, *, link: Link, gateways: bool = False, **_: Any) -> tuple[str, InlineKeyboardMarkup] | None:
    updates = link.of(updates_api.Api, "updates")
    got = await link.batch(updates.plan.call(), updates.installed.call(),
                           link.of(settings_api.Api, "settings").get.call([REPO.key]))
    for one in got:
        if isinstance(one, RemoteError):
            raise one
    plan: Plan = got[0]
    now: Installed = got[1]
    repo: list[Value] = got[2]
    if not plan.tag:
        return None
    tag = str(plan.tag)
    path = rich.path(*steps(ADMIN), Step(words.NAME), tail=words.versions(str(now.version), tag))
    action = words.blocked(tag, words.MOVING) if plan.blocked is not None else ui.row(
        (words.INSTALL, UpdateCB(action="install", tag=tag)))
    under = bar(ADMIN, "home", gateways=gateways, at_root=False)
    assert under is not None
    return path + words.body(str(plan.body), tag, repo[0].text if repo else "") + action, under


screens.register(KIND, _screen, role=ADMIN)


__all__ = ["KIND"]
