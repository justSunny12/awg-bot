"""_bootstrap.py — первое устройство администратора, одно за жизнь установки.

Терминал хоста зовёт, пока администратор не назначен (участник установки без привязки чата); к
участнику с ролью уже привязан аккаунт чата — первое устройство дальше выдаёт бот (`admin_exists`).
Участник установки и профиль администратора — одной транзакцией, до устройства: пир не встал — они
остаются, отметки устройства нет, повтор заводит устройство заново. Повтор с терминала, пока
администратор не назначен, — то же устройство (установщик выдаёт конфиг другим способом); из чата при
выданном — отказ модуля устройств `issued`. Событий нет: итог видит тот, кто действует.
"""
from __future__ import annotations

from awgbot.agent.identity.model import ADMIN_EXISTS
from awgbot.agent.people._ctx import Ctx
from awgbot.agent.people.model import Bootstrap
from awgbot.proto.errors import ApiError

_TERMINAL = "cli:"


def bootstrap(ctx: Ctx) -> Bootstrap:
    terminal = (ctx.actor() or "").startswith(_TERMINAL)
    with ctx.tx():
        admin = ctx.identity.admin()
        if terminal and admin is not None and admin.chat is not None:
            raise ApiError("failed", {"why": ADMIN_EXISTS})
        ctx.identity.admin_ensure()
        profile = ctx.users.admin_ensure()
    device = ctx.devices.admin_device(again=terminal)
    return Bootstrap(profile=profile.id, device=device)


__all__ = ["bootstrap"]
