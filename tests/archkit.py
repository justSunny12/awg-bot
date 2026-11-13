"""Помощники сторожей архитектуры (tests/unit/test_arch_*.py).

Здесь то, что нужно больше чем одному сторожу:
- разбор импортов файла: на любом уровне вложенности, относительные — от
  пакета файла, `importlib.import_module("…")` / `__import__("…")` со
  строковым литералом (позиционно и по имени, относительное имя — от
  названного пакета), цепочки атрибутов от импортированных имён до запретного у чужого
  модуля;
- обращения к механике загрузки и исполнения кода — запрет по упоминанию в
  новых частях (`importlib`, `__import__`, `exec`, `sys.modules`, …);
- правила направления импортов между частями, чужого модуля и договора модулей агента
  (бот берёт у агента, а агент у core — только договоры модулей: `api` и `model`);
- перечень модулей на начало переезда (кому положено наследие);
- кто берёт `sqlite3` и кто сам открывает базу; наследование не от типа данных
  и не от исключения;
- образец значения любого допустимого типа провода — для кругового прохода
  через кодек;
- потолки «только вниз»: разбор дерева продукта один раз на прогон, места
  «файл:строка что», сверка счёта с потолком и перечня — с закрытым списком
  (в том числе перечня «файл число»); где объявлен класс, названный в файле, —
  через импорты, псевдонимы и файлы, подменяющие себя другим модулем;
- вызовы, импорты и функции файла одним обходом; что лежит в словаре, отданном
  вызову (поля события, данные отказа), и что стоит за значением — по
  присваиваниям, записям по ключу, параметрам и функциям того же файла.
"""
from __future__ import annotations

import ast
import builtins
import dataclasses
import enum
import functools
import re
import sys
import types as _types
import typing
from pathlib import Path
from typing import Annotated, Any, Literal, NamedTuple, Union, get_args, get_origin

ROOT = Path(__file__).resolve().parents[1]
PKG = ROOT / "awgbot"
START = ROOT / "tests" / "fixtures" / "arch_modules_at_start.txt"

# ── импорты ─────────────────────────────────────────────────────────────────


class Imp(NamedTuple):
    line: int
    target: str


def module_name(path: Path, root: Path = ROOT) -> str:
    parts = list(path.relative_to(root).with_suffix("").parts)
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def package_of(path: Path, root: Path = ROOT) -> str:
    mod = module_name(path, root)
    return mod if path.name == "__init__.py" else mod.rpartition(".")[0]


def _is_module(name: str, root: Path) -> bool:
    base = root.joinpath(*name.split("."))
    return base.with_suffix(".py").is_file() or (base / "__init__.py").is_file()


def _call_name(node: ast.Call) -> str:
    f = node.func
    return f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else ""


_IMPORTERS = ("import_module", "__import__")


def _arg(node: ast.Call, index: int, keyword: str) -> ast.expr | None:
    if len(node.args) > index:
        return node.args[index]
    return next((k.value for k in node.keywords if k.arg == keyword), None)


def _literal(node: ast.expr | None) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value:
        return node.value
    return None


def _relative(pkg: str, level: int, module: str | None) -> str:
    base = pkg.split(".") if pkg else []
    if level > 1:
        base = base[:len(base) - (level - 1)]
    return ".".join(base + ([module] if module else []))


def _resolve_dotted(name: str, pkg: str) -> str:
    """`.store` / `..x.y` от пакета `pkg`, как это делает importlib."""
    level = len(name) - len(name.lstrip("."))
    return _relative(pkg, level, name[level:] or None)


def _dynamic(node: ast.Call, file_pkg: str) -> str | None:
    """Имя из `import_module(name, package)` / `__import__(name)` со строковыми
    литералами — позиционно или по имени. Относительное имя разрешается от
    названного пакета (`package=`), без него — от пакета файла."""
    if _call_name(node) not in _IMPORTERS:
        return None
    name = _literal(_arg(node, 0, "name"))
    if name is None:
        return None
    if not name.startswith("."):
        return name
    pkg_node = _arg(node, 1, "package") if _call_name(node) == "import_module" else None
    pkg = _literal(pkg_node) if pkg_node is not None else file_pkg
    return _resolve_dotted(name, pkg) if pkg is not None else None


def imports(path: Path, src: str | None = None, *, root: Path = ROOT) -> list[Imp]:
    """Каждый импорт файла: строка и импортируемый модуль. `from X import a`
    даёт `X.a`, если `a` — модуль в дереве `root`, иначе `X`. Сверх того —
    цепочки атрибутов от импортированных имён, упирающиеся в чужое хранилище
    или закрытое (см. `_chain_imports`)."""
    src = path.read_text(encoding="utf-8") if src is None else src
    pkg = package_of(path, root)
    tree = ast.parse(src)
    out: list[Imp] = []
    for node in ast.walk(tree):
        out.extend(_node_imports(node, pkg, root))
    out.extend(_chain_imports(tree, module_name(path, root), pkg, root))
    return out


def _node_imports(node: ast.AST, pkg: str, root: Path) -> list[Imp]:
    if isinstance(node, ast.Import):
        return [Imp(node.lineno, a.name) for a in node.names]
    if isinstance(node, ast.ImportFrom):
        head = _relative(pkg, node.level, node.module) if node.level else (node.module or "")
        # пакета нет на диске (модуль ещё не написан или подставной) — имя считается
        # подмодулем: «имя из __init__» здесь ничем не подтвердить
        unknown = not _is_module(head, root) and (root / head.split(".")[0]).is_dir()
        out = []
        for a in node.names:
            sub = f"{head}.{a.name}"
            out.append(Imp(node.lineno, sub if a.name != "*" and (unknown or _is_module(sub, root)) else head))
        return out
    if isinstance(node, ast.Call):
        name = _dynamic(node, pkg)
        if name is not None:
            return [Imp(node.lineno, name)]
    return []


def _forbidden_path(source: str, full: str) -> bool:
    """Путь цепочки или импортированного имени упирается в запретное: у чужого
    модуля своей части — не договор; из бота в агент и из агента в core — не договор."""
    if foreign_private(source, full, tail=True) is not None:
        return True
    if part_of(source) == "agent" and full.startswith("awgbot.core."):
        return not is_core_contract(full, tail=True)
    return (part_of(source) == "bot" and full.startswith("awgbot.agent.")
            and not is_agent_contract(full, tail=True))


def _chain_imports(tree: ast.AST, source: str, pkg: str, root: Path = ROOT) -> list[Imp]:
    """Цепочки атрибутов от имён, связанных импортом, развёрнутые в полный путь
    (`from awgbot.agent import devices` + `devices.store.x` → `awgbot.agent.devices.store.x`;
    `import awgbot.agent.devices.api` + `awgbot.agent.devices.store` — так же), и
    имена, взятые из модуля (`from awgbot.agent.devices.api import store` →
    `awgbot.agent.devices.api.store`). В счёт идут только те, что упираются в
    запретное у чужого модуля (`_forbidden_path`): остальное правило направления
    уже видит по самому импорту. Модули с начала переезда этим не проверяются
    (их наследие закреплено списком импортов) — новый модуль начинает чистым."""
    if source in start_modules():
        return []
    bound: dict[str, str] = {}
    out: list[Imp] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                bound[a.asname or a.name.split(".")[0]] = a.name if a.asname else a.name.split(".")[0]
        elif isinstance(node, ast.ImportFrom):
            head = _relative(pkg, node.level, node.module) if node.level else (node.module or "")
            for a in node.names:
                if a.name == "*":
                    continue
                full = f"{head}.{a.name}"
                bound[a.asname or a.name] = full
                # имя из модуля (не подмодуль): сам импорт его не назвал
                if _is_module(head, root) and not _is_module(full, root) and _forbidden_path(source, full):
                    out.append(Imp(node.lineno, full))
    inner = {id(n.value) for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
    for node in ast.walk(tree):
        if not isinstance(node, ast.Attribute) or id(node) in inner:
            continue                                      # только самая длинная цепочка
        attrs: list[str] = []
        cur: ast.expr = node
        while isinstance(cur, ast.Attribute):
            attrs.append(cur.attr)
            cur = cur.value
        if isinstance(cur, ast.Name) and cur.id in bound:
            full = ".".join([bound[cur.id], *reversed(attrs)])
            if _forbidden_path(source, full):
                out.append(Imp(node.lineno, full))
    return out


# ── механика загрузки кода ──────────────────────────────────────────────────
#
# В частях proto, core, agent, bot, render, common запрещено само обращение к
# механике загрузки и исполнения кода — в любой форме: перечислять приёмы обхода
# бесполезно, их бесконечно много. Исключения — перечнем «файл: что и зачем»
# в tests/fixtures/arch_loader_exceptions.txt (test_arch_imports.py).
# Это растяжка против невнимательности, а не барьер против намеренного обхода:
# статический разбор не остановит того, кто обходит его нарочно, — от этого
# защищает ревью. Сторож ловит то, что пишется по привычке или по подсказке
# поиска, и делает исключение видимым в диффе.

# модули, импорт которых (и подмодулей) — уже обращение к загрузке кода
LOADER_MODULES = frozenset({"importlib", "imp", "zipimport", "pkgutil", "runpy", "builtins", "pydoc",
                            "code", "codeop", "marshal"})
# те из них, чьё голое имя в коде однозначно (у `code`, `imp` — обычные имена переменных)
_LOADER_MODULE_NAMES = LOADER_MODULES - {"code", "codeop", "imp"}
# имена, обращение к которым — исполнение кода или доступ к загрузчику
LOADER_NAMES = frozenset({"__import__", "__builtins__", "__loader__", "__spec__", "exec", "eval", "compile"})
# атрибуты механики загрузки, на чём бы они ни висели
LOADER_ATTRS = frozenset({"__import__", "__builtins__", "__loader__", "__spec__", "__code__", "CodeType",
                          "import_module", "exec_module", "load_module", "module_from_spec", "find_spec",
                          "find_module", "find_loader", "spec_from_file_location", "spec_from_loader",
                          "zipimporter", "run_module", "run_path", "resolve_name"})
LOADER_STRINGS = LOADER_NAMES | LOADER_ATTRS
# вызовы, чей строковый аргумент — имя атрибута или ключ
_STRING_ACCESS = frozenset({"getattr", "setattr", "hasattr", "delattr", "attrgetter", "methodcaller",
                            "itemgetter", "__getattribute__", "__getattr__", "__getitem__", "get", "pop",
                            "setdefault"})


def _mentions(node: ast.AST, names: set[str]) -> bool:
    return any(isinstance(n, ast.Name) and n.id in names for n in ast.walk(node))


def _loader_module(name: str | None) -> str | None:
    top = (name or "").split(".")[0]
    return top if top in LOADER_MODULES else None


def dynamic_tricks(path: Path, src: str | None = None) -> list[str]:
    """«строка: что (как)» каждого обращения к механике загрузки кода в файле:
    импорт `importlib` (и подмодулей), `imp`, `zipimport`, `pkgutil`, `runpy`,
    `builtins`, `pydoc`, `code`, `codeop`, `marshal`; имена `__import__`,
    `__builtins__`, `__loader__`, `__spec__`, `exec`, `eval`, `compile`; атрибуты
    загрузчика (`import_module`, `exec_module`, `find_spec`, …) на чём угодно;
    `sys.modules` — атрибутом, импортом имени, `getattr`/`vars`/`__dict__`;
    те же имена строкой в `getattr`/`attrgetter`/подписке. Токен до скобки —
    то, что сверяется с перечнем исключений."""
    src = path.read_text(encoding="utf-8") if src is None else src
    tree = ast.parse(src)
    sys_names = {"sys"} | {a.asname for n in ast.walk(tree) if isinstance(n, ast.Import)
                           for a in n.names if a.name == "sys" and a.asname}
    out: list[str] = []

    def hit(node: ast.AST, token: str, how: str) -> None:
        out.append(f"{getattr(node, 'lineno', 0)}: {token} ({how})")

    def strings(node: ast.Call) -> list[str]:
        return [a.value for a in [*node.args, *(k.value for k in node.keywords)]
                if isinstance(a, ast.Constant) and isinstance(a.value, str)]

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                if _loader_module(a.name):
                    hit(node, _loader_module(a.name) or "", "импорт")
                if a.asname in LOADER_NAMES:
                    hit(node, a.asname or "", "имя импорта")
        elif isinstance(node, ast.ImportFrom):
            if not node.level and _loader_module(node.module):
                hit(node, _loader_module(node.module) or "", "импорт")
            for a in node.names:
                if node.module == "sys" and not node.level and a.name in ("modules", "*"):
                    hit(node, "sys.modules", "импорт имени")
                if a.name in LOADER_STRINGS or a.asname in LOADER_NAMES:
                    hit(node, a.asname if a.asname in LOADER_NAMES else a.name, "импорт имени")
        elif isinstance(node, ast.Name):
            if node.id in LOADER_NAMES:
                hit(node, node.id, "имя")
            elif node.id in _LOADER_MODULE_NAMES:
                hit(node, node.id, "имя модуля")
        elif isinstance(node, ast.Attribute):
            if node.attr in LOADER_ATTRS:
                hit(node, node.attr, "атрибут")
            elif node.attr in ("modules", "__dict__") and _mentions(node.value, sys_names):
                hit(node, "sys.modules", f"sys.{node.attr}")
        elif isinstance(node, ast.Call):
            name = _call_name(node)
            if name in _STRING_ACCESS:
                for s in strings(node):
                    if s in LOADER_STRINGS:
                        hit(node, s, f"строкой в {name}")
                    elif s == "modules" and (name in ("attrgetter", "methodcaller")
                                             or any(_mentions(a, sys_names) for a in node.args)):
                        hit(node, "sys.modules", f"строкой в {name}")
            if name in ("getattr", "vars") and node.args and _mentions(node.args[0], sys_names) \
                    and (name == "vars" or _literal(_arg(node, 1, "name")) is None):
                hit(node, "sys.modules", f"{name}(sys, …)")
        elif isinstance(node, ast.Subscript):
            s = _literal(node.slice)
            if s in LOADER_STRINGS:
                hit(node, s or "", "строкой в подписке")
            elif s == "modules" and _mentions(node.value, sys_names):
                hit(node, "sys.modules", "строкой в подписке")
    return out


def loader_tokens(hits: list[str]) -> frozenset[str]:
    """Токены попаданий `dynamic_tricks` — то, что перечисляет исключение."""
    return frozenset(h.split(": ", 1)[1].split(" (", 1)[0] for h in hits)


@functools.lru_cache(maxsize=1)
def start_modules() -> frozenset[str]:
    """Модули на начало переезда: только им положено наследие."""
    return frozenset(ln.strip() for ln in START.read_text(encoding="utf-8").splitlines()
                     if ln.strip() and not ln.startswith("#"))


# ── направление ─────────────────────────────────────────────────────────────

# часть → части awgbot, которые ей можно импортировать
RULES: dict[str, frozenset[str]] = {
    "proto": frozenset({"proto", "common"}),
    "common": frozenset({"common"}),
    "render": frozenset({"proto", "common", "render"}),
    "core": frozenset({"proto", "common", "core"}),
    "agent": frozenset({"proto", "common", "render", "agent"}),
    "bot": frozenset({"proto", "common", "render", "bot"}),
}
# сторонние пакеты: в proto — ни одного, в common — только YAML, в core — только PyNaCl
# (подпись выпусков проверяет core, а ed25519 в стандартной библиотеке нет)
THIRD_PARTY: dict[str, frozenset[str] | None] = {
    "proto": frozenset(), "core": frozenset({"nacl"}), "common": frozenset({"yaml", "ruamel"}),
}
STDLIB = frozenset(sys.stdlib_module_names)
# переходные модули common, которые при импорте читают окружение и YAML установки:
# частям без состояния (proto, core, render) и договорам агента — нельзя
HEAVY_COMMON = ("awgbot.common.config", "awgbot.common.settings")
NO_HEAVY_COMMON = frozenset({"proto", "core", "render"})


def is_heavy_common(target: str, prefix: str = "awgbot") -> bool:
    return any(target == h or target.startswith(h + ".")
               for h in (f"{prefix}{x[len('awgbot'):]}" for x in HEAVY_COMMON))
# договор модуля — `api` (сигнатуры операций) и `model` (типы); путь к нему внутри чужого
# модуля не идёт через его хранилище, такты, события и закрытое
BOT_FROM_AGENT = frozenset({"api", "model"})
CONTRACT = BOT_FROM_AGENT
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
    """`<prefix>.agent.<модуль>(.<вложенный>)*.{api,model}`: модуль — не `kernel`,
    не плоский файл и не закрытый, путь — по `contract_problem`."""
    bits = target.split(".")
    if len(bits) < 4 or bits[0] != prefix or bits[1] != "agent":
        return False
    if bits[2] == "kernel" or bits[2] in AGENT_FLAT or _private(bits[2]):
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


# переходные плоские файлы агента: не пакеты модулей, правило чужого модуля к ним не относится
AGENT_FLAT = frozenset({"models", "enums"})
OWN_PACKAGES = frozenset({"agent", "core", "bot"})


# части, где каждый пакет — модуль с договором (`api.py`, `model.py`): от чужого модуля
# другому модулю — только api и model (в том числе вложенного модуля); ни пакет
# целиком (его `__init__`), ни store, jobs, events, закрытое и прочее.
# Общие слои части — не модули: ядро агента (`agent.kernel`); у core — `os`
# (единственное место запуска процессов), `templates`, `keys`. В боте пакеты — не
# модули с договором (экраны, тексты, клавиатуры), `bot/store` — хранилище всей части.
MODULE_PARTS = frozenset({"agent", "core"})
# сборка части — плоские файлы прямо в её пакете, где договоры модулей получают исполнителей
# (`core/server.py`, точка входа `main.py`): им исполнение модулей своей части импортировать можно
ASSEMBLY = frozenset({"server", "main", "gwserver"})      # gwserver — сборка агента на шлюзе
NOT_MODULES: dict[str, frozenset[str]] = {
    "agent": frozenset({"kernel"}),
    "core": frozenset({"os", "templates", "keys"}),
}


def _whole_module(part: str, other: str) -> bool:
    if part not in MODULE_PARTS or other in NOT_MODULES.get(part, frozenset()) or other in AGENT_FLAT:
        return False
    return not (PKG / part / f"{other}.py").is_file()      # плоский файл части — не модуль


def foreign_private(source: str, target: str, tail: bool = False) -> str | None:
    """Чужой модуль и чужое закрытое. В частях с модулями (agent, core) модуль
    `<часть>.<Y>` от чужого модуля `<часть>.<X>` берёт только договор —
    `….api` / `….model`, в том числе вложенного модуля (`contract_problem`):
    ни сам пакет, ни `store`, `jobs`, `events`, закрытое или что-либо ещё.
    Свой модуль — тот же верхний пакет части. В боте — ни `….store`, ни
    `…._имя` чужого пакета. Исключения: общие слои части и плоские файлы (не
    модули), `bot/store` (хранилище всей части), сборка части (`ASSEMBLY`:
    ей — исполнение модулей своей части, но не закрытое). `tail` — путь цепочки
    атрибутов или импортированного имени: после договора идут его имена."""
    s, t = source.split("."), target.split(".")
    if len(s) < 2 or s[0] != "awgbot" or s[1] not in OWN_PACKAGES or len(t) < 3 or t[:2] != s[:2]:
        return None
    if s[1] == "agent" and len(s) > 2 and s[2] in AGENT_FLAT:
        return None
    if s[1] in MODULE_PARTS and len(s) == 3 and s[2] in ASSEMBLY and not any(_private(seg) for seg in t[2:]):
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


def part_of(module: str) -> str:
    """Часть модуля `awgbot.<часть>.…`; файлы корня пакета — пустая строка."""
    bits = module.split(".")
    return bits[1] if len(bits) > 1 and bits[0] == "awgbot" else ""


def breaks(source: str, target: str) -> str | None:
    """Чем импорт `target` из модуля `source` нарушает направление; `None` — ничем."""
    part = part_of(source)
    top = target.split(".")[0]
    if top == "aiogram" and part != "bot":
        return "aiogram — только в awgbot/bot/"
    if part not in RULES:
        return None                                       # прежние пакеты и корень не ограничиваются
    if top == "awgbot":
        if target == "awgbot.__version__" and part == "common":
            return None                                   # номер версии — в корне пакета, вход к нему — common
        bits = target.split(".")
        if part == "bot" and is_agent_contract(target):
            return None                                   # типы и сигнатуры операций агента — боту можно
        if part == "agent" and is_core_contract(target):
            return None                                   # типы и сигнатуры операций core — агенту, его клиенту, можно
        dest = bits[1] if len(bits) > 1 else ""
        if dest not in RULES[part]:
            return f"{part} → {dest or 'awgbot'}: можно только {', '.join(sorted(RULES[part]))}"
        if part in NO_HEAVY_COMMON and is_heavy_common(target):
            return f"{part} → {target}: читает окружение установки при импорте — бери log/timeouts/version/compat/clock"
        foreign = foreign_private(source, target)
        if foreign is not None:
            return foreign
        return None
    if top in STDLIB:
        return None
    allowed = THIRD_PARTY.get(part)
    if allowed is not None and top not in allowed:
        return f"{part}: сторонний пакет {top}"
    return None


# ── договор модуля агента ──────────────────────────────────────────────────

def _is_type_checking(test: ast.expr) -> bool:
    return ((isinstance(test, ast.Name) and test.id == "TYPE_CHECKING")
            or (isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING"))


def _import_time(body: list[ast.stmt]) -> typing.Iterator[ast.stmt]:
    """Операторы, исполняемые при импорте модуля: всё, кроме тел функций и
    ветки `if TYPE_CHECKING:`."""
    for st in body:
        if isinstance(st, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        yield st
        if isinstance(st, ast.If):
            if not _is_type_checking(st.test):
                yield from _import_time(st.body)
            yield from _import_time(st.orelse)
        elif isinstance(st, (ast.Try, ast.TryStar)):
            yield from _import_time(st.body)
            for h in st.handlers:
                yield from _import_time(h.body)
            yield from _import_time(st.orelse)
            yield from _import_time(st.finalbody)
        elif isinstance(st, (ast.With, ast.For, ast.While, ast.ClassDef)):
            yield from _import_time(st.body)


def contract_imports(path: Path, src: str | None = None, *, root: Path = ROOT,
                     prefix: str = "awgbot") -> list[str]:
    """Импорты уровня модуля в `api.py`/`model.py` агента, которых договору нельзя:
    можно стандартную библиотеку, `proto`, `common` (кроме config и settings, читающих
    окружение установки) и чужие `api`/`model` агента."""
    src = path.read_text(encoding="utf-8") if src is None else src
    pkg = package_of(path, root)
    out = []
    compound = (ast.If, ast.Try, ast.TryStar, ast.With, ast.For, ast.While, ast.ClassDef)
    for st in _import_time(ast.parse(src).body):
        nodes = [st] if isinstance(st, compound + (ast.Import, ast.ImportFrom)) else list(ast.walk(st))
        for imp in (i for n in nodes for i in _node_imports(n, pkg, root)):
            top, *rest = imp.target.split(".")
            if top in STDLIB and top != prefix:
                continue
            if top == prefix and rest and rest[0] in ("proto", "common") and not is_heavy_common(imp.target, prefix):
                continue
            if is_agent_contract(imp.target, prefix):
                continue
            out.append(f"{imp.line}: {imp.target}")
    return out


# ── образцы типов провода ───────────────────────────────────────────────────

# годные значения псевдонимов словаря proto.types: форму проверяет кодек
def _shaped_samples() -> dict[object, object]:
    from awgbot.proto import types as t
    return {
        t.Moment: "2026-11-05T14:05:00+03:00",
        t.Bytes: 1536,
        t.Addr4: "10.8.0.2",
        t.Net4: "10.8.0.0/24",
        t.IfAddr4: "10.8.0.1/24",
        t.Port: 51820,
        t.WgKey: "A" * 43 + "=",
        t.IfName: "awg0",
        t.Actor: "cli:root",
        t.Fd: 0,
    }


class NoSample(TypeError):
    """Для типа не построить образец — значит, кодек его не примет."""


def sample(tp: Any, binding: dict[Any, Any] | None = None) -> Any:
    """Непустое годное значение типа `tp` (предел — по нижней границе)."""
    binding = binding or {}
    if isinstance(tp, typing.TypeVar):
        return sample(binding[tp], binding)
    if tp is bool:
        return True
    if tp is int:
        return 7
    if tp is str:
        return "абв"
    if tp is None or tp is type(None):
        return None
    shaped = _shaped_samples()
    if tp in shaped:
        return shaped[tp]
    origin = get_origin(tp)
    if origin is Annotated:
        from awgbot.proto.types import Max, Min
        base, *meta = get_args(tp)
        lo = next((m.n for m in meta if isinstance(m, Min)), None)
        hi = next((m.n for m in meta if isinstance(m, Max)), None)
        return _sized(base, lo, hi, binding)
    if origin is Literal:
        return get_args(tp)[0]
    if origin in (Union, _types.UnionType):
        rest = [a for a in get_args(tp) if a is not type(None)]
        return sample(rest[0], binding)
    if origin in (tuple, list):
        return _sized(tp, None, None, binding)
    if origin is dict:
        return {"ключ": sample(get_args(tp)[1], binding)}
    if isinstance(tp, type) and issubclass(tp, enum.Enum):
        return next(iter(tp))
    target = origin if origin is not None else tp
    if isinstance(target, type) and dataclasses.is_dataclass(target):
        inner = dict(binding)
        inner.update(zip(getattr(target, "__parameters__", ()), get_args(tp)))
        hints = typing.get_type_hints(target, include_extras=True)
        return target(**{f.name: sample(hints[f.name], inner) for f in dataclasses.fields(target)})
    raise NoSample(f"нет образца для {tp!r}")


def _sized(tp: Any, lo: int | None, hi: int | None, binding: dict[Any, Any]) -> Any:
    origin = get_origin(tp)
    if origin in (tuple, list):
        n = lo if lo is not None else (1 if hi is None or hi >= 1 else 0)
        item = sample(get_args(tp)[0], binding)
        return origin(item for _ in range(n))
    if origin is dict:
        n = lo if lo is not None else 1
        item = sample(get_args(tp)[1], binding)
        return {f"k{i}": item for i in range(n)}
    if tp is int:
        return lo if lo is not None else (min(7, hi) if hi is not None else 7)
    if tp is str:
        n = lo if lo is not None else (min(3, hi) if hi is not None else 3)
        return "я" * n
    value = sample(tp, binding)                           # псевдоним с пределом: образец уже по форме
    size = value if isinstance(value, int) else len(value)
    if (lo is not None and size < lo) or (hi is not None and size > hi):
        raise NoSample(f"образец {value!r} вне предела [{lo}, {hi}]")
    return value


# ── закреплённые снимки ─────────────────────────────────────────────────────

def data_lines(path: Path) -> list[str]:
    return [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip() and not ln.startswith("#")]


def pin_problem(path: Path, sha256: str, lines: int) -> str | None:
    """Снимок на начало ветки не правится: число строк и sha256 файла — как записаны."""
    import hashlib
    got = hashlib.sha256(path.read_bytes()).hexdigest()
    n = len(data_lines(path))
    if got == sha256 and n == lines:
        return None
    name = path.relative_to(ROOT) if path.is_relative_to(ROOT) else path
    return (f"{name} изменён ({n} строк, sha256 {got[:12]}…; закреплено {lines}, "
            f"{sha256[:12]}…): снимок снят один раз с начала ветки переезда и не меняется — верни файл")


# ── опасные средства хоста в новых модулях ──────────────────────────────────
#
# Только для модулей, которых не было на начало переезда (наследие закреплено
# своими списками). Растяжка против невнимательности, как и запрет загрузки кода.

# модули, которые новым модулям частей не импортируются вовсе
BANNED_MODULES = frozenset({"ctypes", "pickle", "marshal", "shelve", "site", "_pickle", "_ctypes"})
# запуск процессов — только core/os/
PROCESS_MODULES = frozenset({"subprocess", "multiprocessing", "_posixsubprocess", "pty"})
_POOL = "ProcessPoolExecutor"
PROCESS_HOME = "awgbot.core.os"
_OS_PROCESS = ("system", "popen", "exec", "spawn", "posix_spawn", "fork")
_ASYNC_PROCESS = frozenset({"create_subprocess_exec", "create_subprocess_shell"})
_SYS_PATH_WRITERS = frozenset({"append", "insert", "extend", "remove", "pop", "clear", "__setitem__", "__iadd__"})


def _under(module: str, base: str) -> bool:
    return module == base or module.startswith(base + ".")


def sqlite_allowed(module: str) -> bool:
    """`sqlite3` — только ядро агента, хранилище модуля агента (файл или пакет
    `store`) и хранилище бота."""
    bits = module.split(".")
    return (_under(module, "awgbot.agent.kernel") or _under(module, "awgbot.bot.store")
            or (bits[:2] == ["awgbot", "agent"] and "store" in bits[3:]))


def _os_process(attr: str) -> bool:
    return any(attr == p or attr.startswith(p) for p in _OS_PROCESS)


def host_problems(module: str, src: str) -> list[str]:
    """«строка: что» каждого опасного средства хоста в новом модуле `module`:
    `from … import *`; запуск процессов вне `core/os/` (`subprocess`,
    `multiprocessing`, `pty`, `concurrent.futures.ProcessPoolExecutor`,
    `os.system|popen|exec*|spawn*|posix_spawn*|fork*`, `asyncio.create_subprocess_exec|shell`); `sqlite3` вне ядра агента и
    хранилищ; `ctypes`, `pickle`, `marshal`, `shelve`, `site`; запись в `sys.path`."""
    tree = ast.parse(src)
    os_names = {"os"} | {a.asname for n in ast.walk(tree) if isinstance(n, ast.Import)
                         for a in n.names if a.name == "os" and a.asname}
    sys_names = {"sys"} | {a.asname for n in ast.walk(tree) if isinstance(n, ast.Import)
                           for a in n.names if a.name == "sys" and a.asname}
    procs_ok = _under(module, PROCESS_HOME)
    out: list[str] = []

    def hit(node: ast.AST, what: str) -> None:
        out.append(f"{getattr(node, 'lineno', 0)}: {what}")

    def judge(node: ast.AST, name: str) -> None:
        top = name.split(".")[0]
        if top in BANNED_MODULES:
            hit(node, f"{top} — новым модулям частей не импортируется")
        elif top in PROCESS_MODULES and not procs_ok:
            hit(node, f"{top} — процессы запускает только core/os/")
        elif top in ("sqlite3", "_sqlite3") and not sqlite_allowed(module):
            hit(node, f"{top} — только agent/kernel, хранилище модуля агента и bot/store")

    def is_sys_path(v: ast.expr) -> bool:
        return isinstance(v, ast.Attribute) and v.attr == "path" and isinstance(v.value, ast.Name) \
            and v.value.id in sys_names

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                judge(node, a.name)
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            if any(a.name == "*" for a in node.names):
                hit(node, f"from {'.' * node.level}{mod} import * — имена только явно")
            if not node.level:
                judge(node, mod)
                for a in node.names:
                    if mod == "os" and _os_process(a.name) and not procs_ok:
                        hit(node, f"os.{a.name} — процессы запускает только core/os/")
                    if mod == "asyncio" and a.name in _ASYNC_PROCESS and not procs_ok:
                        hit(node, f"asyncio.{a.name} — процессы запускает только core/os/")
                    if a.name == _POOL and not procs_ok:
                        hit(node, f"{_POOL} — процессы запускает только core/os/")
                    if mod == "sys" and a.name == "path":
                        hit(node, "sys.path — путь импорта не правится")
        elif isinstance(node, ast.Attribute) and not procs_ok:
            if isinstance(node.value, ast.Name) and node.value.id in os_names and _os_process(node.attr):
                hit(node, f"os.{node.attr} — процессы запускает только core/os/")
            elif node.attr in _ASYNC_PROCESS or node.attr == _POOL:
                hit(node, f"{node.attr} — процессы запускает только core/os/")
        if isinstance(node, ast.Attribute) and is_sys_path(node.value) and node.attr in _SYS_PATH_WRITERS:
            hit(node, f"sys.path.{node.attr} — путь импорта не правится")
        elif isinstance(node, (ast.Assign, ast.AugAssign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for t in targets:
                if is_sys_path(t) or (isinstance(t, ast.Subscript) and is_sys_path(t.value)):
                    hit(node, "запись в sys.path — путь импорта не правится")
    return out


# ── SQLite во всём коде ─────────────────────────────────────────────────────

_SQLITE = ("sqlite3", "_sqlite3")
SQLITE_LEGACY_LAYER = "awgbot.infra.db"                 # прежний слой до переезда: имена берёт, базу сам не открывает


def sqlite_use(src: str) -> tuple[list[int], list[int]]:
    """(строки, где модуль берёт `sqlite3`; строки, где он сам открывает базу —
    `sqlite3.connect` под любым псевдонимом, `from sqlite3 import connect`,
    `sqlite3.Connection(...)`)."""
    tree = ast.parse(src)
    takes: list[int] = []
    opens: list[int] = []
    names: set[str] = set()
    openers: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.name.split(".")[0] in _SQLITE:
                    takes.append(node.lineno)
                    names.add(a.asname or a.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and not node.level and (node.module or "").split(".")[0] in _SQLITE:
            takes.append(node.lineno)
            for a in node.names:
                if a.name in ("connect", "Connection"):
                    opens.append(node.lineno)
                    openers.add(a.asname or a.name)
                elif a.name == "dbapi2":
                    names.add(a.asname or a.name)
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id in names:
            if node.attr == "connect":
                opens.append(node.lineno)
        elif isinstance(node, ast.Call):
            f = node.func
            if isinstance(f, ast.Name) and f.id in openers:
                opens.append(node.lineno)
            elif (isinstance(f, ast.Attribute) and f.attr == "Connection"
                  and isinstance(f.value, ast.Name) and f.value.id in names):
                opens.append(node.lineno)
    return sorted(set(takes)), sorted(set(opens))


# ── наследование — только типы данных и исключения ──────────────────────────
# Поведение собирается композицией (зависимости — аргументами конструктора):
# наследник чужого класса получает его внутренности мимо договора. Типам данных
# и исключениям наследование положено: перечисление, запись, протокол, отказ.

DATA_BASES = frozenset({"Protocol", "Generic", "NamedTuple", "TypedDict",
                        "Enum", "IntEnum", "StrEnum", "Flag", "IntFlag"})
EXCEPTION_BASES = frozenset(n for n, o in vars(builtins).items()
                            if isinstance(o, type) and issubclass(o, BaseException))
_INHERIT_DEPTH = 8


def _base_tail(base: ast.expr) -> str | None:
    if isinstance(base, ast.Subscript):                 # Generic[T], Protocol[T]
        base = base.value
    if isinstance(base, ast.Name):
        return base.id
    if isinstance(base, ast.Attribute):
        return base.attr
    return None


def _is_dataclass(cls: ast.ClassDef) -> bool:
    for d in cls.decorator_list:
        d = d.func if isinstance(d, ast.Call) else d
        if (isinstance(d, ast.Name) and d.id == "dataclass") or (isinstance(d, ast.Attribute) and d.attr == "dataclass"):
            return True
    return False


class _Classes(NamedTuple):
    local: dict[str, ast.ClassDef]
    imported: dict[str, tuple[str, str]]               # имя в файле → (модуль, имя в нём)


def _classes_of(path: Path, src: str | None, root: Path) -> _Classes:
    tree = ast.parse(src if src is not None else path.read_text(encoding="utf-8"))
    pkg = package_of(path, root)
    local = {n.name: n for n in ast.walk(tree) if isinstance(n, ast.ClassDef)}
    imported: dict[str, tuple[str, str]] = {}
    for n in ast.walk(tree):
        if isinstance(n, ast.ImportFrom):
            mod = _relative(pkg, n.level, n.module) if n.level else (n.module or "")
            for a in n.names:
                imported[a.asname or a.name] = (mod, a.name)
    return _Classes(local, imported)


def _module_file(module: str, root: Path) -> Path | None:
    base = root.joinpath(*module.split("."))
    for cand in (base.with_suffix(".py"), base / "__init__.py"):
        if cand.is_file():
            return cand
    return None


def _data_class(name: str, ctx: _Classes, root: Path, depth: int) -> bool:
    """Класс `name`, видимый из файла, — тип данных или исключение: запись
    (`dataclass`) без посторонних предков или наследник разрешённых предков."""
    if depth > _INHERIT_DEPTH:
        return False
    cls = ctx.local.get(name)
    if cls is not None:
        if not cls.bases:
            return _is_dataclass(cls)
        return all(_base_ok(b, ctx, root, depth + 1) for b in cls.bases)
    if name in ctx.imported:
        module, orig = ctx.imported[name]
        path = _module_file(module, root)
        if path is not None:
            return _data_class(orig, _classes_of(path, None, root), root, depth + 1)
    return False


def _base_ok(base: ast.expr, ctx: _Classes, root: Path, depth: int = 0) -> bool:
    tail = _base_tail(base)
    if tail is None:
        return False
    plain = base.value if isinstance(base, ast.Subscript) else base
    if isinstance(plain, ast.Name) and (tail in ctx.local or tail in ctx.imported and _module_file(ctx.imported[tail][0], root)):
        return _data_class(tail, ctx, root, depth)      # своё имя судится по определению, а не по названию
    return tail in DATA_BASES or tail in EXCEPTION_BASES


def inherit_problems(path: Path, src: str | None = None, *, root: Path = ROOT) -> list[str]:
    """«строка: class Имя(предок) — …» каждого наследования не от типа данных и
    не от исключения в файле; метакласс — тоже попадание."""
    text = src if src is not None else path.read_text(encoding="utf-8")
    ctx = _classes_of(path, text, root)
    out: list[str] = []
    for node in ast.walk(ast.parse(text)):
        if not isinstance(node, ast.ClassDef):
            continue
        for b in node.bases:
            if not _base_ok(b, ctx, root):
                out.append(f"{node.lineno}: class {node.name}({ast.unparse(b)}) — "
                           "наследование только для типов данных и исключений")
        for kw in node.keywords:
            if kw.arg == "metaclass":
                out.append(f"{node.lineno}: class {node.name}(metaclass={ast.unparse(kw.value)}) — метакласс")
    return out


def inherit_bases(hits: list[str]) -> frozenset[str]:
    """Предки из попаданий `inherit_problems` — то, что перечисляет строка наследия."""
    return frozenset(h.split("(", 1)[1].split(") — ", 1)[0] for h in hits)


# ── потолки «только вниз» ───────────────────────────────────────────────────
# Сторожа обходов границ считают места в дереве продукта и сверяют счёт с потолком
# (или перечень — с закрытым списком в tests/fixtures/). Обе стороны закрыты: мест
# стало больше — новое нарушение; меньше — потолок опускается тем же коммитом,
# иначе запас молча съест следующая порция.

CYRILLIC = re.compile("[А-Яа-яЁё]")


class Place(NamedTuple):
    file: str                 # путь от корня репозитория
    line: int
    what: str

    def __str__(self) -> str:
        return f"{self.file}:{self.line} {self.what}"


@functools.lru_cache(maxsize=1)
def product_trees() -> dict[str, ast.Module]:
    """Разобранные файлы `awgbot/**` — один раз на процесс прогона: «путь от корня → дерево»."""
    return {p.relative_to(ROOT).as_posix(): ast.parse(p.read_text(encoding="utf-8"))
            for p in sorted(PKG.rglob("*.py"))}


def planted(**files: str) -> dict[str, ast.Module]:
    """Подложенные тексты вместо дерева продукта: имя аргумента — путь, где `__` стоит
    на месте `/` (`awgbot__agent__x__a="…"` → `awgbot/agent/x/a.py`; файл пакета —
    `awgbot__agent__x____init__` → `awgbot/agent/x/__init__.py`)."""
    return {name.replace("____init__", "\0").replace("__", "/").replace("\0", "/__init__") + ".py": ast.parse(src)
            for name, src in files.items()}


def group_of(rel: str, depth: int = 3) -> str:
    """Подпакет файла глубиной `depth` (`awgbot/agent/reserve`); файл прямо в пакете —
    `…/(корень)`."""
    bits = rel.split("/")
    return "/".join(bits[:depth]) if len(bits) > depth else "/".join(bits[:depth - 1]) + "/(корень)"


def module_level(body: list[ast.stmt]) -> typing.Iterator[ast.stmt]:
    """Операторы уровня модуля: тело файла и ветки `if`/`try`/`with` в нём — без тел
    функций и классов."""
    for st in body:
        yield st
        if isinstance(st, ast.If):
            yield from module_level(st.body)
            yield from module_level(st.orelse)
        elif isinstance(st, (ast.Try, ast.TryStar)):
            for part in (st.body, *(h.body for h in st.handlers), st.orelse, st.finalbody):
                yield from module_level(part)
        elif isinstance(st, ast.With):
            yield from module_level(st.body)


def last_name(node: ast.expr) -> str:
    """Последнее имя цепочки: `db` у `db` и у `self.p.db`; у прочего — пустая строка."""
    return node.id if isinstance(node, ast.Name) else node.attr if isinstance(node, ast.Attribute) else ""


def tree_imports(rel: str, tree: ast.AST, known: typing.Collection[str]) -> list[Imp]:
    """Импорты уже разобранного файла `rel` — как `imports`, но без цепочек атрибутов и
    без диска: модуль ли `X.a` из `from X import a`, решает набор путей `known`
    (ключи `product_trees()` или подложенных деревьев)."""
    pkg = ".".join(rel.split("/")[:-1])

    def is_module(name: str) -> bool:
        base = name.replace(".", "/")
        return f"{base}.py" in known or f"{base}/__init__.py" in known

    out: list[Imp] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            out += [Imp(node.lineno, a.name) for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            head = _relative(pkg, node.level, node.module) if node.level else (node.module or "")
            out += [Imp(node.lineno, f"{head}.{a.name}" if a.name != "*" and is_module(f"{head}.{a.name}") else head)
                    for a in node.names]
        elif isinstance(node, ast.Call):
            name = _dynamic(node, pkg)
            if name is not None:
                out.append(Imp(node.lineno, name))
    return out


def _by_file(places: list[Place]) -> str:
    files: dict[str, list[int]] = {}
    for p in places:
        files.setdefault(p.file, []).append(p.line)
    return "\n".join(f"    {f}: строки {', '.join(map(str, sorted(ls)))}" for f, ls in sorted(files.items()))


def ceiling_problems(places: list[Place], ceilings: typing.Mapping[str, int], depth: int = 3) -> tuple[str, str]:
    """(что выросло, что можно опустить) — счёт мест по подпакетам против потолков.
    Подпакета нет среди потолков — его потолок ноль. Пустая строка — нечего сказать."""
    by: dict[str, list[Place]] = {}
    for p in places:
        by.setdefault(group_of(p.file, depth), []).append(p)
    grown = [f"  {g}: стало {len(v)} при потолке {ceilings.get(g, 0)} — новое место среди этих:\n{_by_file(v)}"
             for g, v in sorted(by.items()) if len(v) > ceilings.get(g, 0)]
    slack = [f"  {g}: стало меньше — опусти потолок до {len(by.get(g, ()))} (записано {c})"
             for g, c in sorted(ceilings.items()) if len(by.get(g, ())) < c]
    return "\n".join(grown), "\n".join(slack)


def total_problems(places: list[Place], ceiling: int) -> tuple[str, str]:
    """То же одним числом на всё."""
    n = len(places)
    grown = f"  стало {n} при потолке {ceiling} — новое место среди этих:\n{_by_file(places)}" if n > ceiling else ""
    return grown, (f"  стало меньше — опусти потолок до {n} (записано {ceiling})" if n < ceiling else "")


def closed_list_problems(found: typing.Iterable[str], path: Path, ceiling: int) -> tuple[str, str]:
    """(что выросло, что можно снять) — найденное против закрытого перечня `path` и его
    потолка: новой строки в коде нет в перечне или перечень длиннее потолка — выросло;
    строка перечня больше не находится или потолок выше перечня — снять и опустить."""
    listed = data_lines(path)
    got, name = set(found), path.relative_to(ROOT).as_posix()
    grown = [f"  нет в перечне {name}: {x}" for x in sorted(got - set(listed))]
    if len(listed) > ceiling or len(set(listed)) != len(listed):
        grown.append(f"  перечень {name} — {len(listed)} строк при потолке {ceiling}: он только убывает и без повторов")
    gone = [f"  больше не находится — сними строку из {name}: {x}" for x in sorted(set(listed) - got)]
    if len(listed) < ceiling:
        gone.append(f"  строк в {name} стало меньше — опусти потолок до {len(listed)} (записано {ceiling})")
    return "\n".join(grown), "\n".join(gone)


def counted_list_problems(places: list[Place], path: Path) -> tuple[str, str]:
    """(что выросло, что можно опустить) — счёт мест по файлам против перечня `path` со
    строками «файл число». Файла нет в перечне — его потолок ноль; файл перечня без мест —
    строка снимается."""
    name = path.relative_to(ROOT).as_posix()
    was: dict[str, int] = {}
    grown: list[str] = []
    for ln in data_lines(path):
        f, _, n = ln.rpartition(" ")
        if f in was or not n.isdigit() or n == "0":
            grown.append(f"  строка перечня {name} не по форме «файл число» или повторяет файл: {ln}")
        was[f] = int(n) if n.isdigit() else 0
    now: dict[str, list[int]] = {}
    for p in places:
        now.setdefault(p.file, []).append(p.line)
    grown += [f"  {f}: стало {len(ls)} при потолке {was.get(f, 0)} — новое место среди строк "
              f"{', '.join(map(str, sorted(ls)))}" for f, ls in sorted(now.items()) if len(ls) > was.get(f, 0)]
    slack = [(f"  {f}: стало меньше — опусти потолок до {len(now[f])} (записано {n}) в {name}" if f in now
              else f"  {f}: больше не находится — сними строку из {name}")
             for f, n in sorted(was.items()) if len(now.get(f, ())) < n]
    return "\n".join(grown), "\n".join(slack)


# ── где объявлен класс ──────────────────────────────────────────────────────
# Имя предка в `class X(Имя)` ничего не говорит о том, чей это класс: он приходит импортом
# (в том числе внутри функции), под псевдонимом (`as`, `Base = Имя`), цепочкой от модуля
# (`m.Имя`), перевозом через третий файл и через файл прежнего пути, который подменяет себя
# другим модулем (`sys.modules[__name__] = _same`). Разбор идёт по всем этим формам до файла
# с оператором `class`.

class ClassHome:
    """Файл и строка объявления класса, названного выражением в файле набора `trees`."""

    _DEPTH = 12

    def __init__(self, trees: typing.Mapping[str, ast.Module]) -> None:
        self.trees = trees
        self._names: dict[str, dict[str, tuple[Any, ...]]] = {}
        self._redirect: dict[str, str | None] = {}

    def _plain_file(self, module: str) -> str | None:
        base = module.replace(".", "/")
        return next((c for c in (f"{base}.py", f"{base}/__init__.py") if c in self.trees), None)

    def file_of(self, module: str, depth: int = 0) -> str | None:
        """Файл, который на деле отдаёт импорт `module`: сам модуль или тот, кем он (или
        его пакет) себя подменяет."""
        if depth > self._DEPTH or not module:
            return None
        rel = self._plain_file(module)
        if rel is not None:
            target = self.redirect(rel)
            return self.file_of(target, depth + 1) if target else rel
        head, _, tail = module.rpartition(".")
        parent = self._plain_file(head) if head else None
        target = self.redirect(parent) if parent else None
        return self.file_of(f"{target}.{tail}", depth + 1) if target else None

    def redirect(self, rel: str) -> str | None:
        """Модуль, которым файл подменяет себя (`sys.modules[__name__] = <импортированный модуль>`)."""
        if rel not in self._redirect:
            self._redirect[rel] = None
            names = self.names(rel)
            for st in module_level(self.trees[rel].body):
                if not isinstance(st, ast.Assign) or not isinstance(st.value, ast.Name):
                    continue
                for t in st.targets:
                    if (isinstance(t, ast.Subscript) and isinstance(t.slice, ast.Name) and t.slice.id == "__name__"
                            and isinstance(t.value, ast.Attribute) and t.value.attr == "modules"):
                        b = names.get(st.value.id)
                        if b is not None and b[0] in ("module", "from"):
                            self._redirect[rel] = b[1] if b[0] == "module" else f"{b[1]}.{b[2]}"
        return self._redirect[rel]

    def names(self, rel: str) -> dict[str, tuple[Any, ...]]:
        """Имя в файле → `("class", файл, строка)`, `("from", модуль, имя)`, `("module", модуль)`
        или `("alias", выражение)`; импорты и классы — с любого уровня вложенности."""
        if rel in self._names:
            return self._names[rel]
        out: dict[str, tuple[Any, ...]] = {}
        tree = self.trees[rel]
        pkg = ".".join(rel.split("/")[:-1])
        for n in ast.walk(tree):
            if isinstance(n, ast.ImportFrom):
                head = _relative(pkg, n.level, n.module) if n.level else (n.module or "")
                for a in n.names:
                    out.setdefault(a.asname or a.name, ("from", head, a.name))
            elif isinstance(n, ast.Import):
                for a in n.names:
                    out.setdefault(a.asname or a.name.split(".")[0],
                                   ("module", a.name if a.asname else a.name.split(".")[0]))
        for n in ast.walk(tree):
            if isinstance(n, ast.ClassDef):
                out[n.name] = ("class", rel, n.lineno)
        for n in ast.walk(tree):
            if (isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name)
                    and isinstance(n.value, (ast.Name, ast.Attribute)) and n.targets[0].id not in out):
                out[n.targets[0].id] = ("alias", n.value)
        self._names[rel] = out
        return out

    def of(self, rel: str, expr: ast.expr, depth: int = 0) -> Place | None:
        """Объявление класса, названного выражением `expr` в файле `rel` (`what` — имя класса)."""
        if depth > self._DEPTH:
            return None
        if isinstance(expr, ast.Subscript):                 # Generic[T]
            expr = expr.value
        if isinstance(expr, ast.Name):
            return self.of_name(rel, expr.id, depth)
        chain: list[str] = []
        cur = expr
        while isinstance(cur, ast.Attribute):
            chain.insert(0, cur.attr)
            cur = cur.value
        if not isinstance(cur, ast.Name) or not chain:
            return None
        b = self.names(rel).get(cur.id)
        if b is None or b[0] not in ("module", "from"):
            return None
        mod = b[1] if b[0] == "module" else f"{b[1]}.{b[2]}"
        while len(chain) > 1 and self.file_of(f"{mod}.{chain[0]}") is not None:
            mod = f"{mod}.{chain.pop(0)}"
        f = self.file_of(mod)
        return self.of_name(f, chain[0], depth + 1) if f is not None and len(chain) == 1 else None

    def of_name(self, rel: str, name: str, depth: int = 0) -> Place | None:
        b = self.names(rel).get(name)
        if b is None or depth > self._DEPTH:
            return None
        if b[0] == "class":
            return Place(b[1], b[2], name)
        if b[0] == "alias":
            return self.of(rel, b[1], depth + 1)
        if b[0] == "from":
            f = self.file_of(b[1])
            return self.of_name(f, b[2], depth + 1) if f is not None else None
        return None


@functools.lru_cache(maxsize=1)
def _product_classes() -> ClassHome:
    return ClassHome(product_trees())


def class_home(trees: typing.Mapping[str, ast.Module]) -> ClassHome:
    """Разбор объявлений классов набора `trees`; для дерева продукта — один на процесс прогона."""
    return _product_classes() if trees is product_trees() else ClassHome(trees)


# ── файл одним проходом ─────────────────────────────────────────────────────

class Shape(NamedTuple):
    """То, что сторожа ищут в файле чаще всего, — одним обходом дерева."""
    calls: list[ast.Call]
    froms: list[ast.ImportFrom]
    funcs: list[ast.FunctionDef | ast.AsyncFunctionDef]
    words: frozenset[str]             # имена атрибутов, импортированные имена и строки-имена


def _shape(tree: ast.Module) -> Shape:
    calls: list[ast.Call] = []
    froms: list[ast.ImportFrom] = []
    funcs: list[ast.FunctionDef | ast.AsyncFunctionDef] = []
    words: set[str] = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Call):
            calls.append(n)
        elif isinstance(n, ast.Attribute):
            words.add(n.attr)
        elif isinstance(n, ast.ImportFrom):
            froms.append(n)
            words.update(a.name for a in n.names)
        elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
            funcs.append(n)
        elif isinstance(n, ast.Constant) and isinstance(n.value, str) and n.value.isidentifier():
            words.add(n.value)
    return Shape(calls, froms, funcs, frozenset(words))


def _is_product(trees: typing.Mapping[str, ast.Module]) -> bool:
    """Набор — дерево продукта (а оно уже разобрано: ради вопроса его не разбирают)."""
    return product_trees.cache_info().currsize > 0 and trees is product_trees()


@functools.lru_cache(maxsize=None)
def _product_shape(rel: str) -> Shape:
    return _shape(product_trees()[rel])


def shape_of(trees: typing.Mapping[str, ast.Module], rel: str) -> Shape:
    """Вызовы, импорты `from`, функции и имена файла `rel`; для дерева продукта — один раз на процесс."""
    return _product_shape(rel) if _is_product(trees) else _shape(trees[rel])


# ── что лежит в словаре, отданном вызову ────────────────────────────────────
# Поля события и данные отказа редко собираются литералом на месте вызова: словарь заводят
# именем и дописывают по ключу, получают от функции того же файла, принимают параметром и
# вливают в другой словарь. Разбор идёт по этим формам внутри одного файла.

_FUNCS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)
_SELF = ("self", "cls")


def _key(node: ast.expr) -> str:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else "?"


class Flow:
    """Откуда в файле берутся значения: ключи и значения словаря, названного выражением
    (`parts`), выражения, присвоенные имени (`sources`), и то, чем значение может оказаться
    (`behind`), — по присваиваниям в функции и во внешних от неё, по `return` функции того же
    файла, по значениям параметров по умолчанию и по аргументам вызовов."""

    _DEPTH = 6

    def __init__(self, tree: ast.Module) -> None:
        self.tree = tree
        self._up: dict[int, ast.AST] = {}
        self._defs: dict[str, list[ast.FunctionDef | ast.AsyncFunctionDef]] = {}
        self._calls: dict[str, list[ast.Call]] = {}          # имя функции → вызовы, где она названа
        self._own: dict[int, list[ast.AST]] = {}
        self._binds: dict[int, dict[str, list[ast.expr]]] = {}
        self._writes: dict[int, dict[str, list[tuple[str, Any]]]] = {}
        for node in ast.walk(tree):
            for child in ast.iter_child_nodes(node):
                self._up[id(child)] = node
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                self._defs.setdefault(node.name, []).append(node)
            elif isinstance(node, ast.Call):
                for name in {last_name(node.func), *(last_name(a) for a in node.args)} - {""}:
                    self._calls.setdefault(name, []).append(node)

    def scope(self, node: ast.AST) -> ast.AST:
        """Функция (или модуль), в теле которой стоит узел."""
        cur = self._up.get(id(node))
        while cur is not None and not isinstance(cur, (*_FUNCS, ast.Module)):
            cur = self._up.get(id(cur))
        return cur if cur is not None else self.tree

    def own(self, scope: ast.AST) -> list[ast.AST]:
        """Узлы тела области без тел вложенных функций."""
        if id(scope) not in self._own:
            out, stack = [], list(ast.iter_child_nodes(scope))
            while stack:
                node = stack.pop()
                out.append(node)
                if not isinstance(node, _FUNCS):
                    stack += list(ast.iter_child_nodes(node))
            self._own[id(scope)] = out
        return self._own[id(scope)]

    def _index(self, scope: ast.AST) -> None:
        """Что в области присвоено именам (`_binds`) и что дописано в словари под именами
        (`_writes`: «целиком», «по ключу», «парами»)."""
        binds: dict[str, list[ast.expr]] = {}
        writes: dict[str, list[tuple[str, Any]]] = {}
        for node in self.own(scope):
            if isinstance(node, ast.Assign):
                for t in node.targets:
                    if isinstance(t, ast.Name):
                        binds.setdefault(t.id, []).append(node.value)
                        writes.setdefault(t.id, []).append(("all", node.value))
                    elif isinstance(t, ast.Subscript) and isinstance(t.value, ast.Name):
                        writes.setdefault(t.value.id, []).append(("item", (_key(t.slice), node.value)))
            elif (isinstance(node, (ast.AnnAssign, ast.AugAssign, ast.NamedExpr)) and node.value is not None
                  and isinstance(node.target, ast.Name)):
                binds.setdefault(node.target.id, []).append(node.value)
                writes.setdefault(node.target.id, []).append(("all", node.value))
            elif (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                  and isinstance(node.func.value, ast.Name)):
                if node.func.attr == "update":
                    w = writes.setdefault(node.func.value.id, [])
                    w += [("all", a) for a in node.args]
                    w.append(("pairs", node.keywords))
                elif node.func.attr == "setdefault" and len(node.args) == 2:
                    writes.setdefault(node.func.value.id, []).append(("item", (_key(node.args[0]), node.args[1])))
        self._binds[id(scope)], self._writes[id(scope)] = binds, writes

    @staticmethod
    def params(fn: ast.AST) -> list[str]:
        if not isinstance(fn, _FUNCS):
            return []
        a = fn.args
        return [p.arg for p in (*a.posonlyargs, *a.args, *a.kwonlyargs)]

    @staticmethod
    def _default(fn: ast.AST, name: str) -> list[ast.expr]:
        """Значение параметра по умолчанию (`lambda f=поля: …`)."""
        if not isinstance(fn, _FUNCS):
            return []
        a = fn.args
        pos = [*a.posonlyargs, *a.args]
        pairs = list(zip(pos[len(pos) - len(a.defaults):], a.defaults)) + [
            (p, d) for p, d in zip(a.kwonlyargs, a.kw_defaults) if d is not None]
        return [d for p, d in pairs if p.arg == name]

    def _passed(self, fn: ast.AST, name: str) -> list[ast.expr]:
        """Чем вызовы функции в этом файле наполняют её параметр `name` — и прямые, и
        передачей функции на исполнение (`to_thread(f, …)`, `partial(f, …)`)."""
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            return []
        pos = [p.arg for p in (*fn.args.posonlyargs, *fn.args.args)]
        method = bool(pos) and pos[0] in _SELF
        out: list[ast.expr] = []
        for call in self._calls.get(fn.name, ()):
            f = call.func
            args = list(call.args)
            if last_name(f) == fn.name:
                shift = 1 if method and isinstance(f, ast.Attribute) else 0
            else:
                at = next(i for i, x in enumerate(args) if last_name(x) == fn.name)
                shift, args = (1 if method and isinstance(args[at], ast.Attribute) else 0), args[at + 1:]
            if name in pos and 0 <= pos.index(name) - shift < len(args):
                out.append(args[pos.index(name) - shift])
            out += [k.value for k in call.keywords if k.arg == name]
        return out

    def _given(self, scope: ast.AST, name: str) -> list[ast.expr]:
        return self._default(scope, name) + self._passed(scope, name) if name in self.params(scope) else []

    def sources(self, expr: ast.expr, depth: int = 0) -> list[ast.expr]:
        """Имя — выражения, которые ему присваивали (в своей функции и во внешних), а у
        параметра — значение по умолчанию и аргументы вызовов; иное выражение — оно само.
        Не нашлось — само имя."""
        if not isinstance(expr, ast.Name) or depth > self._DEPTH:
            return [expr]
        found: list[ast.expr] = []
        scope: ast.AST | None = self.scope(expr)
        while scope is not None and not found:
            if id(scope) not in self._binds:
                self._index(scope)
            found = self._binds[id(scope)].get(expr.id, []) or self._given(scope, expr.id)
            if expr.id in self.params(scope):
                break
            scope = None if isinstance(scope, ast.Module) else self.scope(scope)
        out: list[ast.expr] = []
        for one in found:
            out += self.sources(one, depth + 1) if isinstance(one, ast.Name) and one is not expr else [one]
        return out or [expr]

    def behind(self, expr: ast.expr, depth: int = 0) -> list[ast.expr]:
        """Выражения, которыми может оказаться значение: у имени — присвоенное, у вызова
        функции этого файла — то, что она возвращает, у выбора — обе ветки."""
        if depth > self._DEPTH:
            return [expr]
        out: list[ast.expr] = []
        for src in self.sources(expr) if isinstance(expr, ast.Name) else [expr]:
            if isinstance(src, ast.Call) and last_name(src.func) in self._defs:
                for fn in self._defs[last_name(src.func)]:
                    for node in self.own(fn):
                        if isinstance(node, ast.Return) and node.value is not None:
                            out += self.behind(node.value, depth + 1)
            elif isinstance(src, ast.IfExp):
                out += self.behind(src.body, depth + 1) + self.behind(src.orelse, depth + 1)
            elif isinstance(src, ast.Name) and src is not expr:
                out += self.behind(src, depth + 1)
            else:
                out.append(src)
        return out

    def parts(self, expr: ast.expr | None, depth: int = 0,
              seen: set[int] | None = None) -> tuple[list[tuple[str, ast.expr]], list[ast.expr]]:
        """(пары «ключ, значение», неразобранное) словаря, названного выражением. Ключ не
        литералом — `?`. Неразобранное — то, что в словарь влито, а что в нём — не видно
        (чужой словарь, ответ функции другого файла)."""
        items: list[tuple[str, ast.expr]] = []
        opaque: list[ast.expr] = []
        seen = set() if seen is None else seen
        if expr is None or (isinstance(expr, ast.Constant) and expr.value is None):
            return items, opaque
        if depth > self._DEPTH or id(expr) in seen:
            return items, opaque
        seen.add(id(expr))

        def more(node: ast.expr | None) -> None:
            got = self.parts(node, depth + 1, seen)
            items.extend(got[0])
            opaque.extend(got[1])

        def pairs(keywords: list[ast.keyword]) -> None:
            for kw in keywords:
                if kw.arg is None:
                    more(kw.value)
                else:
                    items.append((kw.arg, kw.value))

        if isinstance(expr, ast.Dict):
            for k, v in zip(expr.keys, expr.values):
                if k is None:
                    more(v)
                else:
                    items.append((_key(k), v))
        elif isinstance(expr, ast.Call) and isinstance(expr.func, ast.Name) and expr.func.id == "dict":
            for a in expr.args:
                more(a)
            pairs(expr.keywords)
        elif isinstance(expr, ast.BinOp) and isinstance(expr.op, ast.BitOr):
            more(expr.left)
            more(expr.right)
        elif isinstance(expr, ast.IfExp):
            more(expr.body)
            more(expr.orelse)
        elif isinstance(expr, ast.BoolOp):
            for v in expr.values:
                more(v)
        elif isinstance(expr, ast.DictComp):
            items.append(("?", expr.value))
        elif isinstance(expr, ast.Name):
            scope: ast.AST | None = self.scope(expr)
            while scope is not None:
                if id(scope) not in self._writes:
                    self._index(scope)
                written = self._writes[id(scope)].get(expr.id, [])
                for how, what in written:
                    if how == "all":
                        more(what)
                    elif how == "item":
                        items.append(what)
                    else:
                        pairs(what)
                given = [] if written else self._given(scope, expr.id)
                for arg in given:
                    more(arg)
                if written or given:
                    break
                scope = None if isinstance(scope, ast.Module) else self.scope(scope)
            if scope is None:
                opaque.append(expr)
        elif (isinstance(expr, ast.Subscript) and isinstance(expr.slice, ast.Constant)
              and isinstance(expr.slice.value, int)):
            rows = [b for b in self.behind(expr.value) if isinstance(b, (ast.Tuple, ast.List))
                    and -len(b.elts) <= expr.slice.value < len(b.elts)]
            for row in rows:                                # `поля, тихо = …` одним кортежем
                more(row.elts[expr.slice.value])
            if not rows:
                opaque.append(expr)
        elif isinstance(expr, ast.Call) and last_name(expr.func) in self._defs:
            for fn in self._defs[last_name(expr.func)]:
                for node in self.own(fn):
                    if isinstance(node, ast.Return):
                        more(node.value)
        else:
            opaque.append(expr)
        return items, opaque


def _picked(node: ast.AST) -> tuple[ast.Name, str] | None:
    """`имя["ключ"]` и `имя.get("ключ")` — (имя, ключ)."""
    if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name):
        key: ast.AST | None = node.slice
        base = node.value
    elif (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "get"
          and isinstance(node.func.value, ast.Name) and node.args):
        key, base = node.args[0], node.func.value
    else:
        return None
    return (base, key.value) if isinstance(key, ast.Constant) and isinstance(key.value, str) else None


def reach(flow: Flow, value: ast.expr, depth: int = 3) -> list[ast.expr]:
    """Значение и то, что за ним стоит: присвоенное именам в нём и возвращённое функциями
    этого файла, которые в нём вызваны (до `depth` шагов). У взятого по ключу из словаря,
    собранного в этом файле, — только значение этого ключа, а не весь словарь; за имя, у
    которого берут атрибут или элемент по номеру, разбор не заходит."""
    out, seen, queue = [value], {id(value)}, [(value, 0)]

    def add(found: list[ast.expr], d: int) -> None:
        for src in found:
            if id(src) not in seen:
                seen.add(id(src))
                out.append(src)
                queue.append((src, d + 1))

    while queue:
        top, d = queue.pop()
        if d >= depth:
            continue
        stack: list[ast.AST] = [top]
        while stack:
            n = stack.pop()
            picked = _picked(n)
            mine = [v for k, v in flow.parts(picked[0])[0] if k == picked[1]] if picked else []
            if mine:
                add(mine, d)
                continue
            if (isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)) or isinstance(n, ast.Call):
                add([s for s in flow.behind(n) if s is not n], d)
            whole = not (isinstance(n, ast.Attribute) or (isinstance(n, ast.Subscript)
                                                          and not isinstance(n.slice, ast.Slice)))
            # `имя.поле` и `имя[номер]` — другое значение, чем само имя: за имя не заходим
            stack += [c for c in ast.iter_child_nodes(n) if whole or not isinstance(c, ast.Name)]
    return out


@functools.lru_cache(maxsize=None)
def _product_flow(rel: str) -> Flow:
    return Flow(product_trees()[rel])


def flow_of(trees: typing.Mapping[str, ast.Module], rel: str) -> Flow:
    """Разбор «откуда значения» файла `rel`; для дерева продукта — один на процесс прогона."""
    return _product_flow(rel) if _is_product(trees) else Flow(trees[rel])
