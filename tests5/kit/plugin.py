"""Опись среза резерва: где в поставке лежит резерв. Одна таблица для всех, кто судит границу среза, —
сторожей `tests5/arch/test_plugin_*.py` и искателя импорта прогона без резерва.

Корень — каталог (на конце «/») или файл, путь от корня репозитория; модуль корня — путь через точки без «.py».
Пометка `since`: «есть» — корень в дереве; «будет» — корня ещё нет: коммит, который его заводит, ставит «есть».
Самопроверка (`tests5/kit/test_plugin.py`) держит пометку честной в обе стороны.

Резерв серверов в поставку сейчас не входит: все корни — «будет». Сторожа держат границу и пустой: корень,
который вернётся, не берут извне среза с первого же коммита.
"""
from __future__ import annotations

from typing import Final, Literal, Mapping, NamedTuple

Layer = Literal["agent", "roles", "wire", "core", "registry", "render", "bot", "scripts"]

HERE: Final = "есть"
LATER: Final = "будет"


class Root(NamedTuple):
    layer: Layer
    path: str
    since: str            # "есть" | "будет"
    note: str = ""


CODE: Final[tuple[Root, ...]] = (
    Root("roles", "awgbot/agent/roles/gw_reserve.py", LATER),
    Root("roles", "awgbot/agent/roles/reserve.py", LATER),
    Root("roles", "awgbot/agent/roles/guest.py", LATER),
    Root("core", "awgbot/core/zone/", LATER),
    Root("core", "awgbot/core/pair/", LATER),
    Root("core", "awgbot/core/link/pair.py", LATER, "уходит в core/pair/"),
    Root("core", "awgbot/core/link/rsv.py", LATER, "уходит в core/pair/"),
    Root("core", "awgbot/core/guest.py", LATER),
    Root("core", "awgbot/core/os/zonehost.py", LATER),
    Root("core", "awgbot/core/route/zonelists.py", LATER),
    Root("core", "awgbot/core/fw/host/rsv.py", LATER),
    Root("registry", "awgbot/proto/reserve/", LATER),
    Root("bot", "awgbot/bot/reserve/", LATER),
)

# Скрипты и инструменты среза: файлами, а не маской — новый скрипт резерва попадает в опись строкой.
SCRIPTS: Final[tuple[Root, ...]] = (
    Root("scripts", "install/reserve-gw-setup.sh", LATER),
    Root("scripts", "install/reserve-pair-setup.sh", LATER),
    Root("scripts", "install/reserve-zone-setup.sh", LATER),
    Root("scripts", "install/lib/prevzone.sh", LATER),
    Root("scripts", "install/lib/reserve.sh", LATER),
)

# Тесты среза: каталоги (на «/») и отдельные файлы в общих каталогах, которые проверяют только корни среза.
# Запись — только существующего: тесты возвращаются вместе с корнями.
TESTS: Final[tuple[str, ...]] = ()

# Прежний слой снесён целиком: пометку «(прежний слой)» сторожа ставят по этому перечню, и пустой он
# не даёт пометить ничего. Имя остаётся — сторожа и их самопроверки читают его.
LEGACY: Final[tuple[str, ...]] = ()

# Постоянные импорты корня среза вне среза — «файл → модуль цели» с причиной. Их нет в убывающем перечне:
# перечень уходит в ноль, а эти места остаются; сторож держит таблицу закрытой в обе стороны.
SHARED: Final[Mapping[str, str]] = {}


def _under(name: str, base: str) -> bool:
    return name == base or name.startswith(base + ".")


def _covers(entry: str, rel: str) -> bool:
    return rel.startswith(entry) if entry.endswith("/") else rel == entry


def module(path: str) -> str:
    """`awgbot/core/guest.py` → `awgbot.core.guest`; каталог — без «/» на конце."""
    return path.rstrip("/").removesuffix(".py").replace("/", ".")


def modules() -> tuple[str, ...]:
    return tuple(module(r.path) for r in CODE)


def root_of(name: str) -> str | None:
    """Самый длинный модуль корня, под которым имя: равно ему или продолжает его через «.»."""
    hits = [m for m in modules() if _under(name, m)]
    return max(hits, key=len) if hits else None


def in_slice(rel: str) -> bool:
    """Файл под корнем кода среза (заведённым или будущим) или под тестами среза."""
    return any(_covers(r.path, rel) for r in CODE) or any(_covers(t, rel) for t in TESTS)


def legacy(rel: str) -> bool:
    """Файл прежнего слоя; корень среза внутри прежнего каталога (`awgbot/bot/reserve/`) — не прежний слой."""
    return not in_slice(rel) and any(_covers(x, rel) for x in LEGACY)
