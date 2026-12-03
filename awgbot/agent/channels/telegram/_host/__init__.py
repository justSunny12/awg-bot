"""_host — сторона хоста модуля channels.telegram: что модулю нужно от службы хоста.

Адаптер части бота: файл её окружения с токеном и сам юнит (`unit.adapter_put`, `adapter_on`,
`adapter_settle`, `adapter_off`; включён ли юнит — `unit.state`); токен уходит дескриптором и в журнал не идёт. Отказ службы хоста — `Refused`
с её кодом и причиной: модуль решает по коду; `error` — отказ операции модуля, если решать нечего
(`unavailable{via: "core", …}`). Исполнение — `core.Core` над клиентом службы хоста (одно на все роли).
"""
from __future__ import annotations

from typing import Final, Literal, Protocol

from awgbot.proto.errors import ApiError

Settle = Literal["kept", "restored", "off", "idle"]
# «не узнать», включён ли юнит: systemd не ответил (пусты и активность, и файл юнита) или ответил словом вне перечня
Unsure = Literal["silent", "strange"]


class Refused(Exception):
    """Служба хоста отказала: `code` — вид отказа (`invalid`, `failed`, `unavailable`, …), `why` —
    его причина, `error` — тот же отказ словами договора модуля."""

    def __init__(self, code: str, why: str, error: ApiError) -> None:
        super().__init__(f"{code}" + (f" ({why})" if why else ""))
        self.code: Final = code
        self.why: Final = why
        self.error: Final = error


class Host(Protocol):
    def adapter_put(self, token: str) -> bool:
        """Положить токен и перезапустить часть бота; ответ — был ли прежний файл (отложен до итога).
        Токен не по форме — `Refused(invalid, shape)`, ничего не тронуто."""
        ...

    def adapter_on(self) -> None:
        """Включить и перезапустить часть бота по лежащему файлу токена, не меняя его. Годного файла нет
        или ждёт итога смена токена — `Refused(failed, absent)`, ничего не тронуто."""
        ...

    def adapter_settle(self, accepted: bool) -> Settle:
        """Итог последнего включения: принят — новый файл остаётся; нет — прежний на место (не
        было — адаптер выключен)."""
        ...

    def adapter_off(self) -> bool:
        """Остановить и выключить часть бота, убрать файл токена; ответ — был ли он."""
        ...

    def adapter_enabled(self) -> bool | Unsure:
        """Включён ли юнит части бота на автозагрузку — со слов systemd (`unit.state`); не узнать — почему
        (`Unsure`), а не «нет». Адаптер выключают остановкой и выключением юнита, включают — включением: повтор
        итога (`idle`) его состояния не называет, юнит — называет."""
        ...


__all__ = ["Host", "Refused", "Settle", "Unsure"]
