"""homebridge.py — что главная и «💳 Подписка» пользователя ещё берут у прежнего слоя.

Экраны собираются над агентом (bot/screens/home.py), кроме двух вещей:
  • РФ-доступ — выдан ли он профилю, включён ли хоть на одном устройстве и жив ли канал через
    шлюзы. Модуля маршрутизации на проводе класса `bot` нет, решение остаётся у прежнего слоя;
  • имя бота для ссылок в тексте (`/start sub`, карточки устройств) — его прежний слой
    запомнил на старте процесса.
Сервисы берутся из данных события (bot/screens/bridge), как и у прочих мостов; вне события
сервисов нет — РФ-доступа на экране нет, ссылки — простым текстом, как у прежнего слоя без имени
бота. Модуль уходит, когда маршрутизация придёт на провод.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from awgbot.bot.screens import bridge


@dataclass(frozen=True)
class Legacy:
    """РФ-доступ профиля и имя бота — как их отдавал прежний слой экранам пользователя."""
    routing_visible: bool = False         # функция профилю выдана и развёрнута
    routing_on: bool = False              # включена хоть на одном устройстве
    routing_ok: bool | None = None        # строка «🇷🇺 РФ-доступ …» на главной; None — строки нет
    bot_username: str = ""


def bot_username() -> str:
    """Имя бота для ссылок в тексте; вне события — пусто."""
    return getattr(bridge.get("services"), "bot_username", "") or ""


async def facts(profile: Any, *, health: bool = True) -> Legacy:
    """РФ-доступ профиля `profile` (вид с `id` и `routing_allowed` — их и читает прежний слой) и
    имя бота; `health=False` — только видимость (экрану «💳 Подписка» больше не нужно)."""
    from awgbot.bot.handlers.common import call
    services = bridge.get("services")
    if services is None:
        return Legacy()
    name = bot_username()
    visible = bool(await call(services.routing_client_visible, profile))
    if not health:
        return Legacy(routing_visible=visible, bot_username=name)
    ok = await call(services.routing_health_for_client, profile)
    on = bool(await call(services.routing_profile_on, int(profile.id))) if visible else False
    return Legacy(routing_visible=visible, routing_on=on, routing_ok=ok, bot_username=name)


__all__ = ["Legacy", "bot_username", "facts"]
