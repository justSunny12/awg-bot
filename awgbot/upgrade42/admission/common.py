"""common.py — причины отказа, общие обеим ролям."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Final, Iterator

from .. import check
from ..catalog import files as known
from ..rules.files import OWN, OWN_KEPT, OWN_WAS
from ..rules.settings import Settings, required_v6, settings
from ..site import DATA, DB, Site
from ..source import host
from ..source.db import Base
from ..source.host import Unit
from ..source.state import State
from ..source.transactions import Code as MoveCode
from ..source.transactions import Move

SUPPORTED: Final = frozenset({"4.2.0"})                # точный список поставки: похожий номер — не разрешение
BOT: Final = "awg-bot.service"
DNS: Final = "dnsmasq.service"
PLUMBING: Final = "awg-link-gw.service"
UNITS: Final = (BOT, DNS, PLUMBING, host.FW_TRIAL)     # о них установщик спрашивает systemd перед допуском
CODE: Final = "/opt/awg-bot"
_RESET_DAY: Final = "app.scheduler.monthly_reset_day"
RESET_DAYS: Final = range(1, 29)                        # дни сброса трафика, которые знает 5.0.0
KERNEL_TABLES: Final = frozenset({253, 254, 255})      # default, main, local: их номера фиче не отдать
# место под 5.0.0, которого у 4.2.0 нет: стоящее там — чужое, а шаг переключения лёг бы поверх
_PLACES: Final = ("/etc/awg-bot/agent", "/etc/awg-bot/core", "/etc/awg-bot/bot", "/etc/awg-gw/dns")
_MB: Final = 1024 * 1024
_VENV: Final = 400 * _MB
_SPARE: Final = 50 * _MB
_DOUBLED: Final = (CODE, "/etc/awg-bot", DATA, "/etc/awg-gw", "/var/lib/awg-gw", "/opt/awg-gw")
_STAYS: Final = (f"{DATA}/backups", f"{DATA}/awg-src", f"{CODE}/.u42-code")     # в дубль не идут


@dataclass(frozen=True, slots=True)
class About:
    """Всё, по чему судит допуск. `facts` — каталог ответов системы; `built` — окружение 5.0.0 уже собрано здесь: это
    второй допуск, 4.2.x остановлена."""
    site: Site
    base: Base
    state: State
    moves: tuple[Move, ...]
    units: dict[str, Unit]
    facts: str
    built: str = ""


def moves(code: MoveCode) -> Callable[[About], Iterator[str]]:
    """Ход, который не кончился; стадия, которой программа не знает, — тоже не кончился."""
    def found(a: About) -> Iterator[str]:
        return (m.where for m in a.moves if m.code == code and m.stage != "done")
    return found


def unknown(a: About) -> Iterator[str]:
    yield from map(str, check.unknown(a.base, a.site.role))
    yield from (f"setting:{leaf}" for leaf, fate in _settings(a).fates.items() if fate == "secret")


def _settings(a: About) -> Settings:
    return settings(a.site.conf, a.site.role)


def conf(a: About) -> Iterator[str]:
    """Адреса, которым 5.0.0 быть IPv6 не даст, и чужое там, где 5.0.0 держит своё. В каталоге данных владельцем всего
    становится агент, поэтому чужому файлу там не место вовсе."""
    yield from required_v6(a.site.conf, a.site.role)
    yield from (path for path in known.unknown(a.site.tree, a.site.role)
                if path.startswith(f"{DATA}/") or path.rstrip("/") in _PLACES)
    yield from _own_lists(a) if a.site.role == "gateway" else _reset_day(a)


def _reset_day(a: About) -> Iterator[str]:
    """29–31-го числа 5.0.0 не сбрасывает: взяла бы первое и сбросила бы трафик всем в день переноса."""
    day = a.site.conf.get(_RESET_DAY)
    if day is not None and str(day) not in map(str, RESET_DAYS):
        yield _RESET_DAY


def _own_lists(a: About) -> Iterator[str]:
    """Отпечаток своих списков без самих файлов сошёл бы за «человек удалил всё». При выключенном VPN-транзите 4.2.0
    держит их в `OWN_KEPT`, и 5.0.0 возьмёт их оттуда."""
    if list(a.state.of("gw_own_fp")):
        yield from (f"{OWN_WAS}/{n}" for n in OWN
                    if all(a.site.tree.raw(f"{where}/{n}") is None for where in (OWN_WAS, OWN_KEPT)))


def table(value: object, spare: int = 0) -> bool:
    """Годен ли номер таблицы маршрутов; `spare` — сколько номеров за ним заняты слотами."""
    return isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= 0xFFFF - spare \
        and KERNEL_TABLES.isdisjoint(range(value, value + spare + 1))


def recovery(a: About) -> Iterator[str]:
    """Есть ли куда вернуться. Во втором допуске бот остановлен нами и стоять обязан: запущенный снова писал бы в базу,
    которую уже переносят."""
    unit = a.units[BOT]
    if a.built and (unit.active not in ("inactive", "failed") or unit.pid):
        yield "started"
    if unit.enabled != "enabled" or not unit.path or (not a.built and unit.active != "active"):
        yield BOT
    if not a.site.tree.is_dir(CODE):
        yield CODE


def space(a: About) -> Iterator[str]:
    """Чего не хватает, по файловым системам: «каталог мегабайт». Второй раз окружение и копия 4.2.x уже лежат."""
    root = a.site.root
    skip = (*_STAYS, *([a.built] if a.built else ()))
    base = sum(host.size(root, f"{DB}{end}") for end in ("", "-wal"))
    double = sum(host.size(root, path, skip) for path in (*_DOUBLED, a.site.awg_dir))
    needs = {"/var/lib": (1 if a.built else 2) * base + _SPARE + double}
    if not a.built:
        needs["/opt"] = _VENV
        if a.site.role == "server":
            needs["/var/backups"] = sum(host.size(root, p, _STAYS) for p in (DATA, "/etc/awg-bot", a.site.awg_dir))
    by: dict[int, tuple[str, int, int]] = {}
    for path, need in needs.items():
        at = host.space(root, path)
        first, total, free = by.get(at.device, (path, 0, at.free))
        by[at.device] = (first, total + need, min(free, at.free))
    yield from (f"{path} {-(-(total - free) // _MB)}" for path, total, free in by.values() if total > free)


def ssh_closed(a: About) -> bool:
    return _settings(a).closed

