"""homebridge.py — РФ-доступ профиля и имя бота для главной и «💳 Подписки» пользователя.

Экраны собираются над агентом (bot/screens/home.py): РФ-доступ — выдан ли он профилю, включён ли
хоть на одном устройстве и жив ли канал через шлюзы — приходит в их пачке чтением модуля
маршрутизации (`routing.shown`: из базы и последнего замера монитора, без обращений к сети); здесь
он переводится в прежние имена, которые читают тексты и клавиатуры. Имя бота для ссылок в тексте
(`/start sub`, карточки устройств) прежний слой запомнил на старте процесса — его мост берёт из
данных события (bot/screens/bridge); вне события ссылки — простым текстом, как у прежнего слоя без
имени бота.
"""
from __future__ import annotations

from dataclasses import dataclass

from awgbot.agent.routing.model import Shown
from awgbot.bot.screens import bridge


@dataclass(frozen=True)
class Legacy:
    """РФ-доступ профиля и имя бота — прежними именами экранов пользователя."""
    routing_visible: bool = False         # функция профилю выдана и развёрнута
    routing_on: bool = False              # включена хоть на одном устройстве
    routing_ok: bool | None = None        # строка «🇷🇺 РФ-доступ …» на главной; None — строки нет
    bot_username: str = ""


def bot_username() -> str:
    """Имя бота для ссылок в тексте; вне события — пусто."""
    return getattr(bridge.get("services"), "bot_username", "") or ""


def facts(shown: Shown | None, *, health: bool = True) -> Legacy:
    """РФ-доступ из ответа `routing.shown` (`None` — его нет: доступа на экране нет) и имя бота;
    `health=False` — только видимость (экрану «💳 Подписка» больше не нужно)."""
    name = bot_username()
    visible = shown is not None and bool(shown.visible)
    if shown is None or not health:
        return Legacy(routing_visible=visible, bot_username=name)
    return Legacy(routing_visible=visible, routing_on=visible and int(shown.on) > 0, routing_ok=shown.ok,
                  bot_username=name)


__all__ = ["Legacy", "bot_username", "facts"]
