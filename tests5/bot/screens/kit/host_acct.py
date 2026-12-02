"""Таблица учёта трафика через шлюзы в модели хоста сервера: что агент поставил (`fw.acct_put`) и сколько байт
насчитало ядро (`fw.acct_get`).

Таблицы нет, пока агент её не поставил: первое чтение — «нет», и агент ставит состав. Счётчики — итог сервера
(`ACCT_UP`/`ACCT_DN`) и по устройству состава (`d<N>_up`/`d<N>_dn`); новое устройство состава приходит с нулями,
ушедшее уносит свои. Сколько прошло через линки — факт мира (`grow`), а не ответ, выбранный под экран: опрос
агента складывает приросты сам. Отказ чтения (`broken`) — как у службы, у которой нет утилиты таблиц.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from awgbot.agent.kernel.host import HostRefused
from awgbot.core.fw.model import ACCT_DN, ACCT_RULES, ACCT_UP, AcctDevice, AcctImage
from awgbot.proto.errors import HostRefusal

HANDLE = 7                                     # handle таблицы в ядре: одна постановка — одно поколение показаний


def _names(device: int) -> tuple[str, str]:
    return f"d{int(device)}_up", f"d{int(device)}_dn"


@dataclass
class AcctHost:
    """Таблица учёта: стоит ли (`present`), её линки, подсети и состав, счётчики (имя → байты); `broken` — чтение
    отказывает. `puts` — сколько раз агент ставил состав."""
    present: bool = False
    links: tuple[str, ...] = ()
    subnets: tuple[str, ...] = ()
    devices: tuple[AcctDevice, ...] = ()
    counters: dict[str, int] = field(default_factory=dict)
    broken: bool = False
    puts: int = 0

    def grow(self, up: int, dn: int, device: int | None = None) -> None:
        """Мир: через линки шлюзов прошло `up` байт из подсетей пользователей и `dn` обратно; `device` — чьи
        (его счётчики растут вместе с итогом; `None` — устройства в составе уже нет, растёт только итог)."""
        assert self.present, "таблицы учёта на хосте нет: агент её ещё не ставил"
        named = [(ACCT_UP, up), (ACCT_DN, dn)]
        if device is not None:
            assert any(d.id == device for d in self.devices), f"устройства {device} в составе таблицы нет"
            named += list(zip(_names(device), (up, dn)))
        for name, n in named:
            self.counters[name] = self.counters.get(name, 0) + int(n)

    # ── ответы ──────────────────────────────────────────────────────────────
    def acct_get(self) -> AcctImage | None:
        """`fw.acct_get`: таблица со слов ядра; не ставилась — «нет»."""
        if self.broken:
            raise HostRefused(HostRefusal(op="fw.acct_get", code="failed", why="", detail="", path=""))
        if not self.present:
            return None
        up = {str(d.addr): _names(d.id)[0] for d in self.devices}
        dn = {str(d.addr): _names(d.id)[1] for d in self.devices}
        return AcctImage(handle=HANDLE, rules=ACCT_RULES, counters=dict(self.counters), up=up, dn=dn)

    def acct_put(self, links: tuple[str, ...], subnets: tuple[str, ...], devices: tuple[AcctDevice, ...]) -> bool:
        """`fw.acct_put`: состав таблицы, как у службы: без линков учёта нет и ядро не трогается; тот же состав в
        другом порядке — без изменений; счётчики оставшихся и итог не обнуляются (та же таблица), новые — с нуля,
        ушедшие уходят со своими счётчиками."""
        if not links:
            return False
        image = (tuple(links), tuple(subnets), tuple(devices))
        changed = not self.present or tuple(map(frozenset, image)) != tuple(
            map(frozenset, (self.links, self.subnets, self.devices)))
        keep = {ACCT_UP, ACCT_DN} | {n for d in devices for n in _names(d.id)}
        self.counters = {n: self.counters.get(n, 0) for n in sorted(keep)}
        self.present, self.links, self.subnets, self.devices = True, *image
        self.puts += 1
        return changed


ACCT_ANSWERS: dict[str, str] = {"fw.acct_get": "acct_get", "fw.acct_put": "acct_put"}

__all__ = ["ACCT_ANSWERS", "AcctHost", "HANDLE"]
