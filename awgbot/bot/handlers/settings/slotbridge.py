"""slotbridge.py — экраны слотов шлюзов и то, что для них пока строит прежний слой.

Экраны слотов ходят к модулю слотов агента (handlers/settings/slotcards.py, linkkeys.py), но вокруг
них есть части, которых у агента для бота нет:
  • экран «🛰 Шлюзы», куда возвращают «SMB в туннеле», переключение и снятие, — состояние
    РФ-доступа, списки доменов и переключение трафика у модуля маршрутизации, его на проводе боту нет;
  • переключение трафика на слот — тоже маршрутизация;
  • VPN-транзит слота и его локальные подсети — тел правок у договора слотов ещё нет;
  • снятие слота — отказ переключения трафика тело договора не переводит в код, а запись
    «токен не убран из файла окружения» ведёт прежний слой;
  • замер пинга — действие с памятью отказа, операции у договора нет;
  • строка набора обновлений в карточке — у обновлений своя форма, её виду экрана ещё нет.
Сервисы мост берёт из данных события (bot/screens/bridge), а не из рук обработчика. Отказ прежнего
слоя на действии мост отдаёт обёрнутым (`Refused`, исключение — в `cause`): обработчик говорит его
словами, как прежде; какие отказы ловить, знает прежний модуль экрана «🛰 Шлюзы» (slots).
"""
from __future__ import annotations

from typing import Any

from awgbot.bot.handlers.common import call
from awgbot.bot.screens import bridge


class Refused(Exception):
    """Отказ прежнего слоя на действии; слова — в самом исключении (`cause`)."""

    def __init__(self, cause: BaseException) -> None:
        super().__init__(str(cause))
        self.cause = cause


def _legacy() -> Any:
    return bridge.get("services")


async def gateways_screen() -> tuple[str, Any]:
    """(текст, клавиатура) экрана «🛰 Шлюзы»."""
    from .render import gateways_screen as screen
    parts: tuple[str, Any] = await screen(_legacy())
    return parts


async def fleet(slot: int) -> dict | None:
    """Строка набора обновлений карточки слота; у сборки без набора — `None`."""
    read = getattr(_legacy(), "fleet_card", None)
    if not callable(read):
        return None
    got: dict = await call(read, int(slot))
    return got


async def ping(slot: int) -> int | None:
    """Замер пинга с сервера до шлюза сейчас: успех помнится сутки, отказ — недолго."""
    ms: int | None = await call(_legacy().gateway_ping, int(slot))
    return ms


async def switch(slot: int) -> int:
    """Переложить трафик на слот рукой; ответ — номер слота, который теперь несёт трафик."""
    from .slots import REFUSED
    try:
        gw = await call(_legacy().gateway_switch, int(slot), manual=True)
    except REFUSED as e:
        raise Refused(e) from e
    return int(gw.id)


async def lan_mode(slot: int, on: bool) -> None:
    """VPN-транзит слота."""
    from .slots import REFUSED
    try:
        await call(_legacy().gateway_set_lan_mode, int(slot), on)
    except REFUSED as e:
        raise Refused(e) from e


async def lan_subnets(slot: int, raw: str) -> dict:
    """Локальные подсети слота как их ввёл человек: что взято и что нет (с причиной)."""
    from .slots import REFUSED
    try:
        got: dict = await call(_legacy().gateway_set_lan_subnets, int(slot), raw)
    except REFUSED as e:
        raise Refused(e) from e
    return got


async def remove(slot: int | None) -> tuple[Any, Any, str]:
    """Снять слот: (бывшее устройство — `None`, если слота не было; строка слота, который теперь
    несёт трафик, — `None`, если такого нет; строка о токене бота, который не удалось убрать из
    файла окружения, — пусто, если убран)."""
    from .slots import REMOVE_REFUSED
    legacy = _legacy()
    try:
        prev = await call(legacy.gateway_remove, slot or None)
    except REMOVE_REFUSED as e:
        raise Refused(e) from e
    if prev is None:
        return None, None, ""
    states = await call(legacy.gateway_states)
    now_active = next((x for x in states if x.get("active")), None)
    note = ""
    if await call(legacy.gw_bot_token, slot or None):
        # запись env не удалась — журнал молчать не должен: что и где убрать руками
        from awgbot.bot import texts
        var, path = await call(legacy.gw_token_env_info, slot or None)
        note = texts.gw_token_not_forgotten(prev.name, var, path)
    return prev, now_active, note


__all__ = ["Refused", "fleet", "gateways_screen", "lan_mode", "lan_subnets", "ping", "remove", "switch"]
