"""gateways/ — «🛰 Шлюзы» администратора: список и переключение, параметры доступа, кому он разрешён, карточка шлюза и всё,
что под ней, подключение и замена, смена ключей линка из «🔧 Сервиса».

Экран — модуль: он объявляет себя (`screens.register`) и свои поля ввода (`bot/gateways/entry.py`), нажатия разбирает
своим `make_router`. Корень и параметры — разделы на общем механизме настроек (`bot/settings/section.py`): переключить и
выбрать умеют его обработчики. Показания и действия самого шлюза — вызовом его агента через сервер (`link.of(…, to=слот)`):
нет связи — экран открывается и говорит об этом.

Раздел — только у администратора сервера: фильтр роли стоит на сообщениях и нажатиях узла. Фабрика: в одном процессе
(тесты) строятся несколько диспетчеров.
"""
from __future__ import annotations

from aiogram import Router

from awgbot.bot.filters import RoleFilter
# разделы без своих нажатий: объявляют себя импортом — до того, как общие обработчики настроек соберут перечень разделов
from awgbot.bot.handlers.admin.gateways import listing  # noqa: F401
from awgbot.bot.handlers.admin.gateways import (
    access,
    card,
    drift,
    entry,
    health,
    inside,
    join,
    joining,
    nets,
    own,
    params,
    path,
    peers,
    provision,
    rekey,
    router,
    setup,
    switch,
    transit,
    tunnel,
    users,
    vpn,
)
from awgbot.bot.middleware import ADMIN


def make_router() -> Router:
    # не `router`: так зовётся модуль экрана «Настройка роутера» из перечня ниже
    node = Router(name="admin.gateways")
    node.message.filter(RoleFilter(ADMIN))
    node.callback_query.filter(RoleFilter(ADMIN))
    for part in (
            access,
            card,
            drift,
            entry,
            health,
            inside,
            join,
            joining,
            nets,
            own,
            params,
            path,
            peers,
            provision,
            rekey,
            router,
            setup,
            switch,
            transit,
            tunnel,
            users,
            vpn,
    ):
        node.include_router(part.make_router())
    return node


__all__ = ["make_router"]
