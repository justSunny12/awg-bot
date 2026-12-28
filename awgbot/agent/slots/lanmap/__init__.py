"""lanmap — часть локальных сетей модуля slots (`_ports.LanPart`): подсети слотов, адреса в туннеле, связь
подсетей, VPN-транзит, таблица адресов в туннеле на хосте.

- `space.py` — пространство и схема адресов в туннеле (чистые функции);
- `world.py` — одно чтение: строки слотов, пространство и его проблема, слоты с транзитом, подсети слота в таблице;
- `view.py` — чтения (`lan`, `lan_space`, `peers`, `peer_nets`);
- `nets.py` — разбор пачки подсетей, условия транзита; `acts.py` — действия `lan_nets`, `lan_mode`;
- `table.py` — сверка таблицы адресов в туннеле и таблиц слотов (`ensure`, такт `slots.lanmap`).

Сборка: `Part(ctx)` — строка `parts.lan` в `slots/build.py`; сверх `Ctx` ей ничего не нужно.
"""
from __future__ import annotations

from typing import Final

from awgbot.agent.slots._ctx import Ctx
from awgbot.agent.slots.lanmap import acts, view
from awgbot.agent.slots.lanmap.table import Table
from awgbot.agent.slots.lanmap.world import peer_prefixes, row, world
from awgbot.agent.slots.model import Lan, LanPut, LanSorted, LanText, PeerNets, Peers, SlotId, Twin
from awgbot.proto.types import Net4


class Part:
    def __init__(self, ctx: Ctx) -> None:
        self._ctx: Final = ctx
        self._table: Final = Table(ctx)

    def lan(self, slot: SlotId) -> Lan:
        return view.lan(self._ctx, world(self._ctx), slot)

    def lan_space(self) -> Net4 | None:
        return view.lan_space(world(self._ctx))

    def lan_twins(self) -> list[Net4]:
        """Сети пространства конфигу устройства администратора (порт `configs.Lan`): всё пространство, пока оно
        включено, — от слотов и их подсетей не зависит, и выданный конфиг переживает новые шлюзы и правки подсетей
        без повторной выдачи; выключено — пусто."""
        got = view.lan_space(world(self._ctx))
        return [] if got is None else [got]

    def slot_twins(self, slot: SlotId) -> list[Twin]:
        """Подсети слота и их адреса в туннеле — то же, что `lan(slot).twins`, без чтений остального `Lan`
        (резолвер пользователей у службы хоста, доставка фидов, пространство)."""
        w = world(self._ctx)
        return view.pairs(w, row(w, slot))

    def peers(self, slot: SlotId) -> Peers:
        return view.peers(world(self._ctx), slot)

    def peer_nets(self) -> PeerNets:
        return view.peer_nets(world(self._ctx))

    def lan_nets(self, slot: SlotId, text: LanText) -> LanPut:
        return acts.lan_nets(self._ctx, self._table, slot, text)

    def lan_check(self, slot: SlotId, text: LanText) -> LanSorted:
        return acts.lan_check(self._ctx, slot, text)

    def lan_mode(self, slot: SlotId, on: bool, net: Net4 | None = None) -> None:
        acts.lan_mode(self._ctx, self._table, slot, on, net)

    def ensure(self) -> None:
        self._table.ensure()

    def tick(self) -> None:
        self._table.tick()

    def peer_lan_nets(self, slot: SlotId) -> list[Net4]:
        w = world(self._ctx)
        return [Net4(str(p)) for p in peer_prefixes(w, row(w, slot))]

    def transit(self) -> list[SlotId]:
        return [SlotId(n) for n in world(self._ctx).transit]


__all__ = ["Part"]
