"""api.py — договор модуля route: маркировка VPN-транзита.

Команды — правки образа таблицы транзита: core держит образ целиком и после
каждой правки приводит к нему ядро одной операцией. Ответ действия — изменился
ли образ; образ тот же — хост не трогается.
"""
from __future__ import annotations

from typing import Annotated, Protocol

from awgbot.core.route.model import LISTS, MEMBERS, RULES, SETS, SUBNETS, DomainList, Mark, Members, Rule, SetName, State
from awgbot.proto.ops import act, read
from awgbot.proto.types import Addr4, IfName, Max, Net4


class Api(Protocol):
    @act
    def dst_ensure(self, name: SetName) -> bool:
        """Набор адресов назначений есть. Состав не трогается: его наполняет
        резолвер по мере ответов, и запись стёрла бы накопленное."""

    @act
    def src_put(self, name: SetName, addrs: Annotated[tuple[Addr4, ...], Max(MEMBERS)]) -> bool:
        """Набор адресов устройств — состав целиком (пустой — набор есть и пуст)."""

    @act
    def set_del(self, name: SetName) -> bool:
        """Набора больше нет. На него ссылается правило — `invalid`."""

    @act
    def rules_put(self, rules: Annotated[tuple[Rule, ...], Max(RULES)], mark: Mark) -> bool:
        """Правила маркировки — целиком, по порядку; `mark` — бит метки. Правило
        на набор, которого нет или не того вида, — `invalid`."""

    @act
    def hooks_put(self, subnets: Annotated[tuple[Net4, ...], Max(SUBNETS)]) -> bool:
        """Рубильник маркировки: трафик этих подсетей заходит в правила. Пусто —
        маркировка выключена (наборы и правила остаются)."""

    @act
    def clamp_add(self, link: IfName) -> bool:
        """На линке шлюза подрезается MSS соединений, уходящих в него."""

    @act(time="script")
    def domains_put(self, lists: Annotated[tuple[DomainList, ...], Max(LISTS)]) -> bool:
        """Списки доменов резолвера — все разом: какие домены наполняют какие
        наборы назначений. Core сам собирает конфиг резолвера, проверяет его
        резолвером и перезапускает его (один рестарт на все списки). Не принят
        резолвером или тот не поднялся — прежний конфиг возвращён, `failed`.
        Списки те же — резолвер не трогается (`false`)."""

    @read
    def state(self) -> State:
        """Что стоит в ядре: наборы и их размер, число правил, рубильник, подрезки."""

    @read
    def members(self, names: Annotated[tuple[SetName, ...], Max(SETS)]) -> tuple[Members, ...]:
        """Состав названных наборов в ядре; набора нет — в ответе его нет."""
