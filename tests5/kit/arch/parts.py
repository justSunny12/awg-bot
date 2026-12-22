"""Части пакета и направление импортов между ними; чужой модуль, его договор и закрытое."""
from __future__ import annotations

import sys
from typing import Final

from .paths import PKG


# ── направление ─────────────────────────────────────────────────────────────

# часть → части awgbot, которые ей можно импортировать
RULES: dict[str, frozenset[str]] = {
    "proto": frozenset({"proto", "common"}),
    "common": frozenset({"common"}),
    "render": frozenset({"proto", "common", "render"}),
    "core": frozenset({"proto", "common", "core"}),
    "agent": frozenset({"proto", "common", "render", "agent"}),
    # бот — клиент API агента: от агента ему только договоры модулей (`is_bot_agent_contract`)
    "bot": frozenset({"proto", "common", "render", "bot"}),
    # разовый перенос с 4.2.0: отдельный процесс, чужих исполнителей не берёт (объявления 5.0.0 — `TARGET`); его не
    # импортирует никто
    "upgrade42": frozenset({"proto", "common", "upgrade42"}),
}
# сторонние пакеты: в proto и common — ни одного, в core — только PyNaCl
# (подпись выпусков проверяет core, а ed25519 в стандартной библиотеке нет); бот — Bot API
# библиотекой aiogram и её сетью aiohttp (сессия с потолками соединения и запроса)
THIRD_PARTY: dict[str, frozenset[str] | None] = {
    "proto": frozenset(), "core": frozenset({"nacl"}), "common": frozenset(),
    "bot": frozenset({"aiogram", "aiohttp"}), "upgrade42": frozenset(),
}
# сторонний пакет одному модулю части сверх её правила: `bot.display` читает файл показа `bot/display.yaml`,
# который правят руками (YAML, как прочие настройки установки, — тем же ruamel.yaml, что агент), а читателя
# YAML в `common` нет; прочему боту YAML не нужен — его настройки приходят API агента. `bot.qr` рисует QR выдачи
# конфига из ссылки `vpn://` (кадры серии AmneziaVPN — `qrcode`, анимация из кадров — Pillow): картинку человеку
# собирает тот, кто её показывает, агенту она не нужна. `upgrade42.source.conf` читает настройки 4.2.0 тем же PyYAML,
# что она сама: у ruamel другие правила YAML, и прочитанное разошлось бы с тем, с чем установка работала;
# `upgrade42.verify.files` читает то, что программа записала незнакомым, — мимо её же писателя
THIRD_PARTY_AT: dict[str, frozenset[str]] = {"awgbot.bot.display": frozenset({"ruamel"}),
                                             "awgbot.bot.qr": frozenset({"qrcode", "PIL"}),
                                             "awgbot.upgrade42.source.conf": frozenset({"yaml"}),
                                             "awgbot.upgrade42.verify.files": frozenset({"yaml"})}
STDLIB = frozenset(sys.stdlib_module_names)
# модули common, которые при импорте читают окружение установки:
# частям без состояния (proto, core, render) и договорам агента — нельзя
HEAVY_COMMON = ("awgbot.common.config",)
NO_HEAVY_COMMON = frozenset({"proto", "core", "render", "upgrade42"})


def is_heavy_common(target: str, prefix: str = "awgbot") -> bool:
    return any(target == h or target.startswith(h + ".")
               for h in (f"{prefix}{x[len('awgbot'):]}" for x in HEAVY_COMMON))
# договор модуля — `api` (сигнатуры операций) и `model` (типы), а с ними `needs` — порты, которые модуль ждёт
# от других: их исполнитель и сборка берут тип порта у его хозяина; путь к ним внутри чужого
# модуля не идёт через его хранилище, такты, события и закрытое
CONTRACT = frozenset({"api", "model", "needs"})
CLOSED = frozenset({"store", "jobs", "events"})


def _private(seg: str) -> bool:
    return seg.startswith("_") and not seg.startswith("__")


def contract_problem(rest: list[str], tail: bool = False) -> str | None:
    """Почему путь `rest` внутри чужого модуля (сегменты после `<часть>.<модуль>`) —
    не договор; `None` — договор. Импорт (`tail=False`): последний сегмент — `api`
    или `model`. Цепочка атрибутов или импортированное имя (`tail=True`): после
    первого `api`/`model` идут имена внутри договора. В середине и в хвосте нет
    `store`, `jobs`, `events` и закрытого `_…`; вложенные модули законны."""
    if tail:
        ends = [i for i, b in enumerate(rest) if b in CONTRACT]
        if not ends:
            return "не договор"
        middle, after = rest[:ends[0]], rest[ends[0] + 1:]
    else:
        if not rest or rest[-1] not in CONTRACT:
            return "не договор"
        middle, after = rest[:-1], []
    bad = [b for b in (*middle, *after) if b in CLOSED or _private(b)]
    return f"через {', '.join(bad)}" if bad else None


def is_agent_contract(target: str, prefix: str = "awgbot", tail: bool = False) -> bool:
    """`<prefix>.agent.<модуль>(.<вложенный>)*.{api,model}`: модуль — не общий слой (`kernel`, `wire`),
    не плоский файл и не закрытый, путь — по `contract_problem`."""
    bits = target.split(".")
    if len(bits) < 4 or bits[0] != prefix or bits[1] != "agent":
        return False
    if bits[2] in NOT_MODULES["agent"] or bits[2] in AGENT_FLAT or _private(bits[2]):
        return False
    return contract_problem(bits[3:], tail) is None


def is_core_contract(target: str, prefix: str = "awgbot", tail: bool = False) -> bool:
    """`<prefix>.core.<модуль>(.<вложенный>)*.{api,model}`: модуль — не общий слой
    core (`os`, `templates`, `keys`), не плоский файл части (`server`, `compat`, …)
    и не закрытый; путь — по `contract_problem`. Агент — клиент core: сигнатуры
    операций и типы ему нужны, чтобы звать core и держать его ответы, исполнение — нет."""
    bits = target.split(".")
    if len(bits) < 4 or bits[0] != prefix or bits[1] != "core":
        return False
    if bits[2] in NOT_MODULES["core"] or _private(bits[2]) or (PKG / "core" / f"{bits[2]}.py").is_file():
        return False
    return contract_problem(bits[3:], tail) is None


# Общий договор службы хоста: исход исполнения (`Ran`), причины отказов и предупреждения нужны агенту
# так же, как типы модулей core, а живут одним плоским файлом части. Ровно этот файл, по имени: прочие
# плоские файлы core (`guest`, `server`, …) — исполнение, агенту не положены.
CORE_SHARED_CONTRACT = "awgbot.core.model"


def is_core_shared_contract(target: str, prefix: str = "awgbot") -> bool:
    """`<prefix>.core.model` или имя из него (не закрытое)."""
    head = f"{prefix}{CORE_SHARED_CONTRACT[len('awgbot'):]}"
    if target == head:
        return True
    return target.startswith(head + ".") and not any(_private(b) for b in target[len(head) + 1:].split("."))


# Договор модуля агента, который берёт бот: сигнатуры операций (`api`) и типы (`model`). Порты `needs` —
# между модулями агента, исполнитель порта живёт в агенте; тела, провод агента (`agent.serve`, `agent.wire`),
# ядро и сборка ролей — исполнение, боту не положены.
BOT_CONTRACT = frozenset({"api", "model"})


def is_bot_agent_contract(target: str, prefix: str = "awgbot", tail: bool = False) -> bool:
    """Договор агента по `is_agent_contract`, у которого договорный сегмент — `api` или `model`
    (не `needs`), а модуль — не плоский файл агента (`serve`, `main`, …: тело, а не договор)."""
    if not is_agent_contract(target, prefix, tail):
        return False
    bits = target.split(".")
    if prefix == "awgbot" and (PKG / "agent" / f"{bits[2]}.py").is_file():
        return False
    rest = bits[3:]
    head = next(b for b in rest if b in CONTRACT) if tail else rest[-1]
    return head in BOT_CONTRACT


# плоские файлы агента, общие всем его модулям: не пакеты модулей, правило чужого модуля к ним не относится
AGENT_FLAT = frozenset({"enums"})
OWN_PACKAGES = frozenset({"agent", "core"})


# части, где каждый пакет — модуль с договором (`api.py`, `model.py`): от чужого модуля
# другому модулю — только api и model (в том числе вложенного модуля); ни пакет
# целиком (его `__init__`), ни store, jobs, events, закрытое и прочее.
# Общие слои части — не модули: ядро агента (`agent.kernel`) и провод агента (`agent.wire`: конверт,
# токен, слова каналов — ими по природе пользуются обе стороны каждого канала); у core — `os`
# (единственное место запуска процессов) и `keys`.
MODULE_PARTS = frozenset({"agent", "core"})
# сборка части — место, где договоры модулей получают исполнителей (`core/server.py`, точка входа
# `main.py`, сборка ролей агента — пакет `agent/roles/`, вход слияния копии вне процесса агента — `agent/restore.py`): им исполнение модулей своей части импортировать
# можно. Сборка-файл — только на верхнем уровне части; у сборки-пакета сборка — каждый его файл.
ASSEMBLY = frozenset({"server", "main", "roles", "restore"})
ASSEMBLY_PACKAGES: dict[str, frozenset[str]] = {"agent": frozenset({"roles"})}
# Закрытое модулей своей части, которое сборке всё же можно: исполнители портов наружу (хост, сеть,
# файлы). Сборка — единственное место, где модуль получает исполнителя порта; прочее закрытое
# (`_ctx`, `_relay`, …) — внутренность модуля, сборке тоже нельзя.
ASSEMBLY_EXECUTORS = frozenset({"_host", "_net", "_files"})
# Пакет сборки ролей агента — не модуль с договором: его договорную часть (`Assembled`, порядки ролей)
# берут провод и ядро агента, как брали плоский файл; закрыты у него, как у общих слоёв, store и `_…`.
NOT_MODULES: dict[str, frozenset[str]] = {
    "agent": frozenset({"kernel", "wire", "roles"}),
    "core": frozenset({"os", "keys"}),
}


def _whole_module(part: str, other: str) -> bool:
    if part not in MODULE_PARTS or other in NOT_MODULES.get(part, frozenset()) or other in AGENT_FLAT:
        return False
    return not (PKG / part / f"{other}.py").is_file()      # плоский файл части — не модуль


def _assembly_reach(segs: list[str]) -> bool:
    """Путь сборки внутрь модуля своей части (сегменты после `<часть>.`) без закрытого либо с
    первым закрытым сегментом — исполнителем порта (`ASSEMBLY_EXECUTORS`) внутри модуля."""
    for i, seg in enumerate(segs):
        if _private(seg):
            return i > 0 and seg in ASSEMBLY_EXECUTORS
    return True


def _is_assembly(s: list[str]) -> bool:
    """Источник (сегменты пути) — сборка части: файл `ASSEMBLY` на её верхнем уровне либо любой файл
    пакета `ASSEMBLY_PACKAGES`."""
    if s[1] not in MODULE_PARTS or len(s) < 3:
        return False
    return (len(s) == 3 and s[2] in ASSEMBLY) or s[2] in ASSEMBLY_PACKAGES.get(s[1], frozenset())


def foreign_private(source: str, target: str, tail: bool = False) -> str | None:
    """Чужой модуль и чужое закрытое. В частях с модулями (agent, core) модуль
    `<часть>.<Y>` от чужого модуля `<часть>.<X>` берёт только договор —
    `….api` / `….model`, в том числе вложенного модуля (`contract_problem`):
    ни сам пакет, ни `store`, `jobs`, `events`, закрытое или что-либо ещё.
    Свой модуль — тот же верхний пакет части. Исключения: общие слои части и
    плоские файлы (не модули) — у них закрыты только `….store` и `…._имя`; сборка части (`ASSEMBLY`:
    ей — исполнение модулей своей части, из закрытого — только исполнители портов
    `ASSEMBLY_EXECUTORS`). `tail` — путь цепочки
    атрибутов или импортированного имени: после договора идут его имена."""
    s, t = source.split("."), target.split(".")
    if len(s) < 2 or s[0] != "awgbot" or s[1] not in OWN_PACKAGES or len(t) < 3 or t[:2] != s[:2]:
        return None
    if s[1] == "agent" and len(s) > 2 and s[2] in AGENT_FLAT:
        return None
    if _is_assembly(s) and _assembly_reach(t[2:]):
        return None                                   # сборка части: единственное место, где встречаются исполнители
    own, other = (s[2] if len(s) > 2 else ""), t[2]
    if own == other:
        return None
    who = f"{s[1]}.{own or '(корень)'} → {target}"
    if _private(other):
        return f"{who}: закрытое не импортируется"
    if _whole_module(s[1], other):
        why = contract_problem(t[3:], tail)
        if why is not None:
            return f"{who}: чужой модуль — только api и model ({why})"
        return None
    for seg in t[3:]:
        if seg == "store" or _private(seg):
            return f"{who}: чужое хранилище и закрытое не импортируются — ходи через {s[1]}.{other}.api"
    return None


# объявления 5.0.0 — схема базы роли и её настройки: их одним файлом берёт программа переноса (`upgrade42.target`), чтобы не держать
# своей копии схемы. Он же собирает роль над одноразовой копией — примет ли 5.0.0 собранное: отсюда сборка ролей и ядро, которое
# ей даёт вход процесса агента; модули частей не положены и ему
TARGET: Final = "awgbot.upgrade42.target"
TARGET_TAKES: Final = frozenset({
    "awgbot.agent.roles", "awgbot.agent.roles.server", "awgbot.agent.roles.gateway", "awgbot.agent.settings.model",
    "awgbot.agent.kernel.events.Queue", "awgbot.core.link.allow",     # конфиг линка прочтёт ли служба хоста — её же разбором
    "awgbot.core.link._res", "awgbot.core.iface.conf", "awgbot.core.iface.store",      # откроет ли линк и возьмёт ли пира — её же правилом
    *(f"awgbot.agent.kernel.{m}" for m in ("clock", "conf", "db", "events", "host", "migrate", "schedrun", "schema", "state", "wiring"))})


def part_of(module: str) -> str:
    """Часть модуля `awgbot.<часть>.…`; файлы корня пакета — пустая строка."""
    bits = module.split(".")
    return bits[1] if len(bits) > 1 and bits[0] == "awgbot" else ""


def breaks(source: str, target: str) -> str | None:
    """Чем импорт `target` из модуля `source` нарушает направление; `None` — ничем."""
    part = part_of(source)
    top = target.split(".")[0]
    if top == "aiogram" and part != "bot":
        return "aiogram — только часть бота"
    if part not in RULES:
        return None                                       # корень пакета (`__main__`) не ограничивается
    if top == "awgbot":
        if target == "awgbot.__version__" and part == "common":
            return None                                   # номер версии — в корне пакета, вход к нему — common
        if source == TARGET and target in TARGET_TAKES:
            return None
        bits = target.split(".")
        if part == "agent" and (is_core_contract(target) or is_core_shared_contract(target)):
            return None                                   # типы и сигнатуры операций core — агенту, его клиенту, можно
        if part == "bot" and bits[1:2] == ["agent"]:
            if is_bot_agent_contract(target):
                return None                               # бот — клиент агента: его договоры, не исполнение
            return f"bot → {target}: от агента боту — только договор модуля (api, model)"
        dest = bits[1] if len(bits) > 1 else ""
        if dest not in RULES[part]:
            return f"{part} → {dest or 'awgbot'}: можно только {', '.join(sorted(RULES[part]))}"
        if part in NO_HEAVY_COMMON and is_heavy_common(target):
            return f"{part} → {target}: читает окружение установки при импорте — бери log/timeouts/version/clock"
        foreign = foreign_private(source, target)
        if foreign is not None:
            return foreign
        return None
    if top in STDLIB:
        return None
    allowed = THIRD_PARTY.get(part)
    if allowed is not None and top not in allowed and top not in THIRD_PARTY_AT.get(source, ()):
        return f"{part}: сторонний пакет {top}"
    return None
