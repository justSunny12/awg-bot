"""link — часть линка модуля slots (`_ports.LinkPart`): линк слота — согласованное и живое, пинг, факты
файерволу, приём линков и сверка порта, линк уходящего слота, пометка устройства шлюзом.

- `slotlink.py` — линк слота для службы хоста (`SlotLink`) и адреса сторон /30;
- `read.py` — чтения (`links`, `link`, `link_state`, `fw_links`);
- `ping.py` — пинг и его память;
- `adopt.py` — ход такта `slots.links` по линкам; `remove.py` — линк уходящего слота;
- `claim.py` — слова линка в обычной сессии (`claim`).

Имя линка: номер 1 — линк обвязки (`app.routing.gw_interface`), прочие — `awglink<N>` (`_slot.link_name` основы).
Переезда юнита линка обвязки на нынешний шаблон (`slot_put(reassert)`) нет: на хостах выпуска 4.2 он уже прошёл.

Сборка: `Part(ctx)` — строка `parts.link` в `slots/build.py`; сверх `Ctx` ей ничего не нужно. От соседних частей
берёт: смену ключей линка и строку I1 (`parts.rekey.rekey_state`, `parts.rekey.i1` — поля `Link.rekey`,
`Link.i1`), подсети соседей и слоты с транзитом (`parts.lan.peer_lan_nets`, `parts.lan.transit`).
"""
from __future__ import annotations

from typing import Final

from awgbot.agent.slots._ctx import Ctx
from awgbot.agent.slots._ports import Words
from awgbot.agent.slots.link import adopt, claim, ping, read, remove
from awgbot.agent.slots.model import Link, LinkFact, LinkState, SlotId


class Part:
    def __init__(self, ctx: Ctx) -> None:
        self._ctx: Final = ctx
        self._words: Final = claim.Words(ctx)

    def links(self) -> list[Link]:
        return read.links(self._ctx)

    def link(self, slot: SlotId) -> Link:
        return read.link(self._ctx, slot)

    def link_state(self, slot: SlotId) -> LinkState:
        return read.link_state(self._ctx, slot)

    def ping(self, slot: SlotId) -> int | None:
        return ping.ping(self._ctx, slot)

    def fw_links(self) -> list[LinkFact]:
        return read.fw_links(self._ctx)

    def drop(self, slot: SlotId, link_if: str, link_port: int, link_cidr: str, first: bool) -> None:
        remove.drop(self._ctx, slot, link_if, link_port, link_cidr, first)

    def tidy(self) -> None:
        adopt.tidy(self._ctx)

    def words(self) -> Words:
        return self._words


__all__ = ["Part"]
