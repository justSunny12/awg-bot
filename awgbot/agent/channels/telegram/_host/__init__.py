"""_host — сторона хоста модуля channels.telegram: что модулю нужно от службы хоста.

Адаптер части бота: файл её окружения с токеном и сам юнит (`unit.adapter_put`, `adapter_settle`,
`adapter_off`); токен уходит дескриптором и в журнал не идёт. Кто стучался в порт приёма
(`fw.host_counters` набора `tg_seen4`): SYN виден до отбрасывания. Отказ службы хоста — `Refused`
с её кодом и причиной: модуль решает по коду; `error` — отказ операции модуля, если решать нечего
(`unavailable{via: "core", …}`). Исполнение — `core.Core` над клиентом службы хоста (одно на все роли).
"""
from __future__ import annotations

from typing import Final, Literal, Protocol

from awgbot.proto.errors import ApiError

Settle = Literal["kept", "restored", "off", "idle"]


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

    def adapter_settle(self, accepted: bool) -> Settle:
        """Итог последнего включения: принят — новый файл остаётся; нет — прежний на место (не
        было — адаптер выключен)."""
        ...

    def adapter_off(self) -> bool:
        """Остановить и выключить часть бота, убрать файл токена; ответ — был ли он."""
        ...

    def seen(self) -> tuple[tuple[str, int], ...]:
        """Адреса, стучавшиеся в порт приёма, и сколько пакетов с каждого."""
        ...


__all__ = ["Host", "Refused", "Settle"]
