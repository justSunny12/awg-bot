"""api.py — договор модуля fw: команды core о файерволе хоста."""
from __future__ import annotations

from typing import Annotated, Protocol

from awgbot.core.fw.model import TRY_MAX, TRY_MIN, Counted, DropImage, HostPut, HostSpec, HostState, Relay, SetLive
from awgbot.proto.ops import act, read
from awgbot.proto.types import Addr4, Applied, Max, Min

SetName = Annotated[str, Max(31)]        # имя набора таблицы хоста — из закрытого перечня core

DROP_MAX = 4096                          # адресов в списке блокировок


class Api(Protocol):
    @act
    def drop_put(self, addrs: Annotated[tuple[Addr4, ...], Max(DROP_MAX)], gen: int) -> Applied:
        """Заблокированные адреса — список целиком: пакеты с этих адресов через
        хост не пересылаются. Тот же список — хост не трогается; поколение не
        новее принятого при другом списке — `stale`."""

    @read
    def drop_get(self) -> DropImage:
        """Принятый список и его поколение."""

    @read
    def drop_live(self) -> tuple[Addr4, ...]:
        """Что стоит в ядре сейчас (расхождение с принятым core чинит сам, тактом)."""

    @act
    def host_put(self, spec: HostSpec) -> HostPut:
        """Таблица файервола хоста — принятая: она стоит в ядре и грузится при
        старте системы. Та же, что принята, — хост не трогается (идёт проба —
        идёт дальше). Другая — проверяется, записывается в файл загрузки и
        ставится в ядро; шла проба — она снята, ответ это говорит. Ядро не
        приняло — прежний файл возвращён, `failed`."""

    @act
    def host_try(self, spec: HostSpec, seconds: Annotated[int, Min(TRY_MIN), Max(TRY_MAX)]) -> None:
        """Пробная таблица: только в ядро и только на срок — по сроку core сам
        возвращает принятую. Файл загрузки не трогается. Проба уже идёт —
        таблица меняется, срок остаётся прежним: продлить пробу нельзя.
        Принятой таблицы ещё нет — `invalid`."""

    @act
    def host_try_end(self) -> bool:
        """Снять пробу сейчас: в ядре — принятая таблица. `false` — пробы не было."""

    @read
    def host_state(self) -> HostState:
        """Стоит ли таблица, совпадает ли файл загрузки с принятой, есть ли в ней
        маскарад, сколько секунд осталось пробе."""

    @read
    def host_set(self, name: SetName) -> SetLive:
        """Состав набора таблицы в ядре."""

    @read
    def host_counters(self, name: SetName) -> Annotated[tuple[Counted, ...], Max(65536)]:
        """Элементы динамического набора со счётчиками пакетов."""

    @read
    def host_relay(self) -> Relay:
        """Правило пересылки хвоста UDP и число пакетов, прошедших через него."""
