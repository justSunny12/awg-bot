"""Опись среза резерва: где в поставке лежит резерв. Одна таблица для всех, кто судит границу среза, —
сторожей `tests5/arch/test_plugin_*.py` и искателя импорта прогона без резерва.

Корень — каталог (на конце «/») или файл, путь от корня репозитория; модуль корня — путь через точки без «.py».
Пометка `since`: «есть» — корень в дереве; «будет» — корня ещё нет: коммит, который его заводит, ставит «есть».
Самопроверка (`tests5/kit/test_plugin.py`) держит пометку честной в обе стороны.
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
    Root("agent", "awgbot/agent/reserve/", HERE, "сервер"),
    Root("agent", "awgbot/agent/gw/reserve/", HERE, "шлюз"),
    Root("agent", "awgbot/agent/quorum/", HERE, "правила кворума обеих ролей"),
    Root("roles", "awgbot/agent/roles/gw_reserve.py", LATER),
    Root("roles", "awgbot/agent/roles/reserve.py", LATER),
    Root("roles", "awgbot/agent/roles/guest.py", LATER),
    Root("wire", "awgbot/agent/wire/pair/", HERE),
    Root("wire", "awgbot/agent/wire/quorum/", HERE, "сюда же формы разделов и блоков резерва канала шлюза"),
    Root("core", "awgbot/core/zone/", HERE),
    Root("core", "awgbot/core/pair/", LATER),
    Root("core", "awgbot/core/link/pair.py", HERE, "уходит в core/pair/"),
    Root("core", "awgbot/core/link/rsv.py", HERE, "уходит в core/pair/"),
    Root("core", "awgbot/core/guest.py", HERE),
    Root("core", "awgbot/core/os/zonehost.py", HERE),
    Root("core", "awgbot/core/route/zonelists.py", HERE),
    Root("core", "awgbot/core/fw/host/rsv.py", LATER),
    Root("registry", "awgbot/proto/reserve/", LATER),
    Root("render", "awgbot/render/reserve/", HERE),
    Root("bot", "awgbot/bot/reserve/", LATER),
)

# Скрипты и инструменты среза: файлами, а не маской — новый скрипт резерва попадает в опись строкой.
SCRIPTS: Final[tuple[Root, ...]] = (
    Root("scripts", "install/reserve-gw-setup.sh", HERE),
    Root("scripts", "install/reserve-pair-setup.sh", HERE),
    Root("scripts", "install/reserve-zone-setup.sh", HERE),
    Root("scripts", "install/lib/prevzone.sh", HERE),
    Root("scripts", "install/lib/reserve.sh", LATER),
    Root("scripts", "tools/rsvafter.py", HERE),
    Root("scripts", "tools/rsvbusy.py", HERE),
    Root("scripts", "tools/rsvhome.py", HERE),
    Root("scripts", "tools/rsvopen.py", HERE),
    Root("scripts", "tools/rsvzonedrop.py", HERE),
)

# Тесты среза: каталоги (на «/») и отдельные файлы в общих каталогах, которые проверяют только корни среза.
TESTS: Final[tuple[str, ...]] = (
    "tests5/reserve/", "tests5/gw/reserve/", "tests5/core/zone/", "tests5/wire/pair/", "tests5/wire/quorum/",
    "tests5/core/guest/", "tests5/core/os/test_core5_os_zonehost.py", "tests5/core/os/test_core5_os_guestfs.py",
)

LEGACY: Final[tuple[str, ...]] = (
    "awgbot/domain/", "awgbot/infra/", "awgbot/util/", "awgbot/runtime/", "awgbot/bot/",
    "awgbot/agent/server.py", "awgbot/agent/gwserver.py",
)

# Место привязки → единственный модуль исполнений, который ему можно брать: исполнения части ставит
# только её привязка, иначе часть нельзя ни снять, ни заменить одним местом.
ATTACH: Final[Mapping[str, str]] = {
    "awgbot/agent/roles/reserve.py": "awgbot.agent.reserve.serves",
    "awgbot/agent/roles/gw_reserve.py": "awgbot.agent.gw.reserve.serves",
}

# Постоянные импорты корня среза вне среза — «файл → модуль цели» с причиной. Их нет в убывающем перечне:
# перечень уходит в ноль, а эти места остаются; сторож держит таблицу закрытой в обе стороны.
SHARED: Final[Mapping[str, str]] = {
    "awgbot/agent/wire/gwchan/forms.py → awgbot.agent.wire.quorum.words":
        "форма слов семейства quorum: словарь канала шлюза — один на поставку",
}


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
