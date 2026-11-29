"""roles.py — словарь роли установки: чем бот сервера и бот шлюза различаются в общих экранах.

Роль установки — слово роли из привета агента (`server`, `gateway`); это не роль человека в чате
(администратор, пользователь, держатель — по ответу агента), поэтому модуль и тип зовутся иначе:
`roles.py`, `BotRole`.

В каркасе у роли — имя (для журнала, не для ветвлений) и переводчик данных кнопок разделов.
Слова роли и её разделы настроек приходят с разделами.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from aiogram.filters.callback_data import CallbackData

from awgbot.bot.callbacks import GwCB, Menu, SetCB

# (раздел, действие, ключ, значение) — внутренний язык разделов
Action = tuple[str, str, str, str]


class RoleCB(Protocol):
    """Переводчик между внутренним языком разделов — (раздел, действие, ключ, значение) — и данными
    кнопки роли. Классы данных кнопок не меняются: упакованные строки в чатах должны работать. У бота
    сервера перевод прямой (`SetCB`). У бота шлюза — таблица имён, уже разосланных в чатах (`GwCB`),
    и общее правило для всего остального: `GwCB(action="<раздел>/<действие>", val="<ключ>[|значение]")`.
    Разбор возвращает раздел пустым у ключевых действий (tgl/edit/cyc): его находят по ключам
    разделов."""

    def pack(self, sec: str, act: str = "open", key: str = "", val: str = "") -> CallbackData: ...

    def parse(self, data: str | None) -> Action | None: ...

    def menu(self) -> CallbackData:
        """Данные «в меню» из корня настроек — главная роли."""
        ...


class _MainCB:
    def pack(self, sec: str, act: str = "open", key: str = "", val: str = "") -> CallbackData:
        return SetCB(sec=sec, act=act, key=key, val=val)

    def parse(self, data: str | None) -> Action | None:
        if not str(data or "").startswith("set:"):
            return None
        try:
            cb = SetCB.unpack(str(data))
        except (ValueError, TypeError):
            return None
        return cb.sec, cb.act, cb.key, cb.val

    def menu(self) -> CallbackData:
        return Menu(action="main")


# имена бота шлюза, уже разосланные в чатах: открытие разделов, ключевые действия, действия
_GW_OPEN = {"root": "settings", "notify": "notify", "email": "email", "mon": "mon",
            "svc": "svc", "upd": "updates", "ssh": "ssh", "lan": "lan"}
_GW_KEYED = {"toggle": "tgl", "edit": "edit", "cycle": "cyc"}
_GW_DO = {("email", "setup"): "em_setup", ("email", "check"): "em_check", ("email", "test"): "em_test",
          ("email", "forget"): "em_forget", ("email", "forget!"): "em_forget!",
          ("svc", "awg"): "restart", ("svc", "awg!"): "restart!",
          ("svc", "bot"): "botrestart", ("svc", "bot!"): "botrestart!"}
_GW_OPEN_R = {v: k for k, v in _GW_OPEN.items()}
_GW_KEYED_R = {v: k for k, v in _GW_KEYED.items()}
_GW_DO_R = {v: k for k, v in _GW_DO.items()}


class _GatewayCB:
    def pack(self, sec: str, act: str = "open", key: str = "", val: str = "") -> CallbackData:
        if act == "open" and sec in _GW_OPEN:
            return GwCB(action=_GW_OPEN[sec], val=key)
        if sec == "upd" and act == "toggle" and key == "notify":
            return GwCB(action="upd_toggle")
        if act in _GW_KEYED:
            return GwCB(action=_GW_KEYED[act], val=key)
        if act == "do" and (sec, key) in _GW_DO:
            return GwCB(action=_GW_DO[(sec, key)], val=val)
        return GwCB(action=f"{sec}/{act}", val=f"{key}|{val}" if val else key)

    def parse(self, data: str | None) -> Action | None:
        if not str(data or "").startswith("gw:"):
            return None
        try:
            cb = GwCB.unpack(str(data))
        except (ValueError, TypeError):
            return None
        a, v = cb.action, cb.val or ""
        if a == "upd_toggle":
            return "upd", "toggle", "notify", ""
        if a in _GW_OPEN_R:
            return _GW_OPEN_R[a], "open", v, ""
        if a in _GW_KEYED_R:
            return "", _GW_KEYED_R[a], v, ""       # раздел — по ключу
        if a in _GW_DO_R:
            sec, key = _GW_DO_R[a]
            return sec, "do", key, v
        if "/" in a:
            sec, act = a.split("/", 1)
            key, _, val = v.partition("|")
            return sec, act, key, val
        return None

    def menu(self) -> CallbackData:
        return GwCB(action="panel")


@dataclass(frozen=True)
class BotRole:
    name: str                           # "main" | "gateway" — для журнала, не для ветвлений
    cb: RoleCB = field(compare=False)   # переводчик данных кнопок роли


MAIN = BotRole(name="main", cb=_MainCB())
GATEWAY = BotRole(name="gateway", cb=_GatewayCB())

# слово роли привета агента → словарь роли
_BY_WORD = {"server": MAIN, "gateway": GATEWAY}


def of(word: str) -> BotRole | None:
    """Словарь роли установки по слову роли привета; незнакомое слово — None (бот этой роли не ведёт)."""
    return _BY_WORD.get(word)


__all__ = ["Action", "RoleCB", "BotRole", "MAIN", "GATEWAY", "of"]
