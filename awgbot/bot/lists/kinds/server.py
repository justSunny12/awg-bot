"""server.py — виды основного бота вне слотов (админ): имена SSH-доступа, которые
не резолвятся, и кто потеряет связь при завершении переезда профилей (над агентом)."""
from __future__ import annotations

from awgbot.bot import ui
from awgbot.bot.callbacks import SetCB
from awgbot.bot.handlers.common import call
from awgbot.bot.texts import lists as tl

from .. import Kind, View, register

ADMIN = ("admin",)


async def fwunres(services, ref: int, key: str, chat_id: int) -> View | None:
    """Имена списка входа, которые не резолвятся, — весь список. Читает модуль фильтра агента
    (`firewall.state`, тот же ответ, что у раздела); вне события (вид позван напрямую) и у сборки без
    фильтра входа — прежнее чтение."""
    from awgbot.bot.screens import firewall as fws
    from awgbot.bot.texts.fmt import _e
    agent = fws.agent_of_event()
    if agent is not None:
        names = [str(n) for n in (await agent.firewall.state()).unresolved]
    else:
        names = list((await call(services.firewall_screen)).get("unresolved") or [])
    return View(title=tl.FWUNRES_TITLE, rows=[f"<code>{_e(n)}</code>" for n in names],
                count=str(len(names)) if names else "", empty=tl.UNRES_EMPTY, back=ui.back(SetCB(sec="fw")))


async def migdrop(services, ref: int, key: str, chat_id: int) -> View | None:
    """«профиль — устройство»: недавно активные, кто ещё не подключился на новой
    конфигурации, — то же, что называет подтверждение «🚚 Завершить переезд?».
    Читает агент одной пачкой (состояние рычага и что произойдёт при завершении);
    вне события (вид позван напрямую) — прежние чтения."""
    from awgbot.bot.screens import bridge
    from awgbot.bot.texts.fmt import _e
    agent = bridge.get("agent")
    if agent is not None:
        from awgbot.bot.screens import migration as mg
        running, dropped = await mg.dropped(agent)
    else:
        running = await call(services.migration_running)
        dropped = (await call(services.migration_finish_preview))[1] if running else []
    if not running:
        return View(title="", empty=tl.MIGRATION_NOT_RUNNING, back=ui.back(SetCB(sec="svc")))
    return View(title=tl.MIGDROP_TITLE, rows=[_e(x) for x in dropped], count=str(len(dropped)) if dropped else "",
                empty=tl.MIGDROP_EMPTY, back=ui.back(SetCB(sec="mig", act="do", key="finish")))


register(Kind("fwunres", "main", ADMIN, fwunres))
register(Kind("migdrop", "main", ADMIN, migdrop))
