"""Сторожа-потолки: договор модуля агента — единственная его поверхность; мимо него не прибавляется.

Два счёта по `awgbot/agent/**`:

- публичные методы исполнителя вне договора. Исполнитель — класс, который сборка модуля отдаёт
  ядру третьим аргументом `Built[…](имя, договор, исполнитель, …)`: вызовом класса прямо там или
  именем, которому вызов присвоен в той же функции; договор — класс вторым аргументом (с его
  предками-протоколами). Публичный метод исполнителя, которого нет в договоре, — теневой договор:
  сосед зовёт его через порт, а договор об этом не знает (`EXECUTORS`, по «файл.Класс»; класс,
  отданный нескольким договорам, сверяется с их объединением). Договор без сборки, которая его
  отдаёт, сторож не сверял бы вовсе — такие договоры названы закрытым перечнем `NO_ASSEMBLY`;
- порты-мешки: протокол порта (класс `Protocol` вне `api.py`) больше чем с 20 методами.
  Такой порт — не «что модулю нужно от соседа», а весь сосед целиком. Закрытый перечень
  «файл Класс число» — `down_bag_ports.txt` рядом: число методов только убывает,
  новых мешков не появляется.

Закрытое между вложенными подпакетами составных модулей судит `test_nested_imports.py`.

Цена ошибки: метод вне договора меняют как внутренний — и ломают соседа, о котором договор
молчит; порт на полсотни методов нечем подменить в тесте и некуда перевесить при переезде соседа.
"""
from __future__ import annotations

import ast
from pathlib import Path
from typing import Mapping

from tests5.kit.arch import Place, _arg, _base_tail, class_home, data_lines, planted, product_trees

AGENT = "awgbot/agent/"
WIRING = "awgbot/agent/kernel/wiring.py"              # где объявлен `Built` ядра
HERE = Path(__file__).resolve().parent
BAG = 20                                                # методов у порта: больше — мешок
BAGS_LIST = HERE / "down_bag_ports.txt"

# публичных методов исполнителя, которых нет в договоре, который ему отдан, — только вниз
EXECUTORS: dict[str, int] = {}                          # сейчас — ни одного
# договоры (`api.py` с классом `Api`), которых ни одна сборка не отдаёт исполнителю, — только убывает
# (`gw` и `reserve` — договоры составных модулей: их операции отдают сборки вложенных модулей)
NO_ASSEMBLY = frozenset({"awgbot/agent/gw/api.py", "awgbot/agent/reserve/api.py"})
BAGS_CEILING = 1                                        # портов-мешков

_Func = (ast.FunctionDef, ast.AsyncFunctionDef)


# ── исполнитель и договор ───────────────────────────────────────────────────

def public_methods(cls: ast.ClassDef) -> set[str]:
    """Публичные методы класса: функции тела и имена, которым в теле присвоено значение
    (`name = _impl.name`), без констант."""
    out = set()
    for st in cls.body:
        if isinstance(st, _Func) and not st.name.startswith("_"):
            out.add(st.name)
        elif isinstance(st, ast.Assign):
            out |= {t.id for t in st.targets
                    if isinstance(t, ast.Name) and not t.id.startswith("_") and not t.id.isupper()}
    return out


def _class(trees: Mapping[str, ast.Module], place: Place | None) -> ast.ClassDef | None:
    if place is None or place.file not in trees:
        return None
    return next((n for n in ast.walk(trees[place.file])
                 if isinstance(n, ast.ClassDef) and n.lineno == place.line and n.name == place.what), None)


def _contract_methods(trees: Mapping[str, ast.Module], place: Place | None, depth: int = 0) -> set[str]:
    """Методы договора вместе с его предками (кроме самих `Protocol` и `Generic`)."""
    cls = _class(trees, place)
    if cls is None or place is None or depth > 6:
        return set()
    out = public_methods(cls)
    for base in cls.bases:
        if _base_tail(base) not in ("Protocol", "Generic"):
            out |= _contract_methods(trees, class_home(trees).of(place.file, base), depth + 1)
    return out


def _is_built(trees: Mapping[str, ast.Module], rel: str, call: ast.Call) -> bool:
    """Вызов `Built` ядра (одноимённый класс модуля — не сборка)."""
    f = call.func.value if isinstance(call.func, ast.Subscript) else call.func
    if not ((isinstance(f, ast.Name) and f.id == "Built") or (isinstance(f, ast.Attribute) and f.attr == "Built")):
        return False
    home = class_home(trees).of(rel, f)
    return home is not None and home.file == WIRING


def built_seats(trees: Mapping[str, ast.Module]) -> tuple[list[tuple[Place, Place, Place]], list[Place]]:
    """(место вызова, класс исполнителя, класс договора) каждого `Built[…](…)` агента; и места,
    где исполнитель или договор сторож не узнал («что» — выражение исполнителя)."""
    home = class_home(trees)
    seats, unknown = [], []
    for rel, tree in trees.items():
        if not rel.startswith(AGENT):
            continue
        seen: set[int] = set()
        scopes: list[ast.AST] = [tree, *(n for n in ast.walk(tree) if isinstance(n, _Func))]
        for scope in reversed(scopes):                       # ближайшая функция — раньше объемлющей
            assigned: dict[str, ast.Call] = {}
            for n in ast.walk(scope):
                if isinstance(n, ast.Assign) and isinstance(n.value, ast.Call):
                    assigned.update({t.id: n.value for t in n.targets if isinstance(t, ast.Name)})
            for call in ast.walk(scope):
                if not isinstance(call, ast.Call) or id(call) in seen or not _is_built(trees, rel, call):
                    continue
                seen.add(id(call))
                contract, ex = _arg(call, 1, "contract"), _arg(call, 2, "api")
                if isinstance(ex, ast.Name) and ex.id in assigned:
                    ex = assigned[ex.id]
                ex_home = home.of(rel, ex.func) if isinstance(ex, ast.Call) else None
                c_home = home.of(rel, contract) if contract is not None else None
                if ex_home is None or c_home is None:
                    unknown.append(Place(rel, call.lineno, ast.unparse(ex) if ex is not None else "?"))
                else:
                    seats.append((Place(rel, call.lineno, "Built"), ex_home, c_home))
    return seats, unknown


def _short(p: Place) -> str:
    return f"{p.file.removeprefix(AGENT).removesuffix('.py')}.{p.what}"


def beyond_contract(trees: Mapping[str, ast.Module]) -> dict[str, list[str]]:
    """Исполнитель «файл.Класс» → его публичные методы вне договоров, которые ему отданы."""
    contracts: dict[Place, set[str]] = {}
    for _, ex, contract in built_seats(trees)[0]:
        contracts.setdefault(ex, set()).update(_contract_methods(trees, contract))
    out = {}
    for ex, methods in contracts.items():
        cls = _class(trees, ex)
        if cls is not None:
            out[_short(ex)] = sorted(public_methods(cls) - methods)
    return out


def unassembled(trees: Mapping[str, ast.Module]) -> set[str]:
    """Договоры агента (`api.py` с классом `Api`), которых ни одна сборка не отдаёт исполнителю."""
    apis = {rel for rel, tree in trees.items() if rel.startswith(AGENT) and rel.endswith("/api.py")
            and any(isinstance(n, ast.ClassDef) and n.name == "Api" for n in tree.body)}
    return apis - {c.file for _, _, c in built_seats(trees)[0]}


def _count_problems(found: Mapping[str, list[str]], ceilings: Mapping[str, int]) -> tuple[str, str]:
    grown = [f"  {k}: стало {len(v)} при потолке {ceilings.get(k, 0)} — вне договора: {', '.join(v)}"
             for k, v in sorted(found.items()) if len(v) > ceilings.get(k, 0)]
    slack = [f"  {k}: стало меньше — опусти потолок до {len(found.get(k, ()))} (записано {c})"
             for k, c in sorted(ceilings.items()) if len(found.get(k, ())) < c]
    return "\n".join(grown), "\n".join(slack)


# ── порты-мешки ─────────────────────────────────────────────────────────────

def bag_ports(trees: Mapping[str, ast.Module], limit: int = BAG) -> list[Place]:
    """Протоколы вне `api.py` агента, у которых методов больше `limit`; «что» места — `Класс число`."""
    out = []
    for rel, tree in trees.items():
        if not rel.startswith(AGENT) or rel.endswith("/api.py"):
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef) and any(_base_tail(b) == "Protocol" for b in node.bases):
                n = sum(isinstance(st, _Func) for st in node.body)
                if n > limit:
                    out.append(Place(rel, node.lineno, f"{node.name} {n}"))
    return out


def bag_problems(places: list[Place], listed: list[str]) -> tuple[list[str], list[str]]:
    """(выросло, можно опустить): мешок вне перечня или толще записанного; тоньше записанного или снят."""
    was = {tuple(ln.split()[:2]): int(ln.split()[2]) for ln in listed}
    now = {(p.file, p.what.split()[0]): int(p.what.split()[1]) for p in places}
    grown = [f"{f} {c}: методов {n}" + (f" при записанных {was[f, c]}" if (f, c) in was else " — нового мешка в перечне нет")
             for (f, c), n in sorted(now.items()) if n > was.get((f, c), 0)]
    slack = [f"{f} {c}: методов стало {now.get((f, c), 0)} — " + ("запиши это число" if (f, c) in now else "сними строку")
             for (f, c), n in sorted(was.items()) if now.get((f, c), 0) < n]
    return grown, slack


# ── потолки ─────────────────────────────────────────────────────────────────

def test_public_methods_of_an_executor_beyond_its_contract_only_go_down():
    grown, slack = _count_problems(beyond_contract(product_trees()), EXECUTORS)
    assert not grown, ("публичный метод исполнителя, которого нет в договоре модуля, — теневой договор; "
                       "нужен соседу — впиши в договор, не нужен — закрой `_`:\n" + grown)
    assert not slack, slack


def test_every_assembly_names_an_executor_and_a_contract_the_guard_can_find():
    """Сборка, чьего исполнителя сторож не узнал, не сверялась бы вовсе."""
    _, unknown = built_seats(product_trees())
    assert unknown == [], "исполнитель или договор сборки не узнан:\n  " + "\n  ".join(map(str, unknown))


def test_contracts_without_an_assembly_are_a_closed_list():
    found = unassembled(product_trees())
    assert not found - NO_ASSEMBLY, f"договор без сборки, которая его отдаёт: {sorted(found - NO_ASSEMBLY)}"
    assert not NO_ASSEMBLY - found, f"договор получил сборку — сними строку: {sorted(NO_ASSEMBLY - found)}"


def test_bag_ports_are_a_closed_list_and_only_get_thinner():
    listed = data_lines(BAGS_LIST)
    grown, slack = bag_problems(bag_ports(product_trees()), listed)
    assert not grown, (f"порт больше чем с {BAG} методами — не порт, а весь сосед; новому порту — только то, "
                       "что модулю нужно:\n  " + "\n  ".join(grown))
    assert not slack, f"порт похудел — поправь {BAGS_LIST.name}:\n  " + "\n  ".join(slack)
    assert len(listed) <= BAGS_CEILING, f"мешков в перечне {len(listed)} при потолке {BAGS_CEILING}"
    assert len(listed) == BAGS_CEILING, f"мешков стало меньше — опусти потолок до {len(listed)}"


def test_the_walk_sees_the_assemblies_and_the_ports_of_the_agent():
    """Сторож не зелёный по пустоте: сборок модулей и протоколов портов в агенте — десятки."""
    trees = product_trees()
    seats, _ = built_seats(trees)
    assert len(seats) >= 40, f"сборок модулей найдено {len(seats)} — сторож смотрит не туда"
    ports = [n for rel, t in trees.items() if rel.startswith(AGENT) and not rel.endswith("/api.py")
             for n in ast.walk(t) if isinstance(n, ast.ClassDef) and any(_base_tail(b) == "Protocol" for b in n.bases)]
    assert len(ports) >= 50, f"протоколов портов найдено {len(ports)} — сторож смотрит не туда"


# ── сторож видит подложенное ────────────────────────────────────────────────

_API = ("from typing import Protocol\n"
        "class Api(Protocol):\n    def get(self, n: int) -> int: ...\n    def put(self, n: int) -> None: ...\n")
_WIRING = "class Built:\n    pass\n"


def test_the_guard_sees_planted_methods_beyond_the_contract():
    trees = planted(
        awgbot__agent__kernel__wiring=_WIRING,
        awgbot__agent__x__api=_API,
        awgbot__agent__x__ops="class X:\n    LIMIT = 3\n    def get(self, n): ...\n    def put(self, n): ...\n"
                              "    def shadow(self): ...\n    def _own(self): ...\n    alias = _impl\n",
        awgbot__agent__x__ctx="class Ctx:\n    def helper(self): ...\n",
        awgbot__agent__x__build="from awgbot.agent.kernel.wiring import Built\nfrom awgbot.agent.x.api import Api\n"
                                "from awgbot.agent.x.ops import X\nfrom awgbot.agent.x.ctx import Ctx\n"
                                "def build(base):\n    ctx = Ctx(base)\n    return Built[Api]('x', Api, X(ctx))\n",
        awgbot__agent__y__api="from typing import Protocol\nfrom awgbot.agent.x.api import Api as XApi\n"
                              "class Api(XApi, Protocol):\n    def more(self) -> None: ...\n",
        awgbot__agent__y__ops="class Y:\n    def get(self, n): ...\n    def put(self, n): ...\n    def more(self): ...\n",
        awgbot__agent__y__build="from awgbot.agent.kernel.wiring import Built\n"
                                "from awgbot.agent.y import api as y_api, ops as y_ops\nfrom awgbot.agent.x import api as x_api\n"
                                "class Helper:\n    def get(self, n): ...\n    def aside(self): ...\n"
                                "def build(base):\n    ops = y_ops.Y()\n"
                                "    return (Built[y_api.Api]('y', y_api.Api, ops),\n"
                                "            Built[x_api.Api]('x2', x_api.Api, Helper()))\n",
        awgbot__agent__z__api=_API)
    assert beyond_contract(trees) == {"x/ops.X": ["alias", "shadow"], "y/ops.Y": [], "y/build.Helper": ["aside"]}, \
        "исполнитель — третий аргумент сборки, договор — с предками; прочие классы сборки не сверяются"
    assert unassembled(trees) == {"awgbot/agent/z/api.py"}
    grown, slack = _count_problems(beyond_contract(trees), {"x/ops.X": 1, "q/ops.Q": 2})
    assert "x/ops.X: стало 2 при потолке 1 — вне договора: alias, shadow" in grown
    assert slack == "  q/ops.Q: стало меньше — опусти потолок до 0 (записано 2)"


def test_an_executor_the_guard_cannot_name_is_reported():
    trees = planted(awgbot__agent__kernel__wiring=_WIRING, awgbot__agent__x__api=_API,
                    awgbot__agent__x__build="from awgbot.agent.kernel.wiring import Built\n"
                                            "from awgbot.agent.x.api import Api\n"
                                            "def build(base, make):\n    return Built[Api]('x', Api, make(base))\n")
    seats, unknown = built_seats(trees)
    assert seats == [] and [p.what for p in unknown] == ["make(base)"]
    trees["awgbot/agent/x/rec.py"] = ast.parse("from dataclasses import dataclass\n@dataclass\nclass Built:\n"
                                               "    gen: int\ndef save(n):\n    return Built(gen=n)\n")
    assert len(built_seats(trees)[1]) == 1, "одноимённый класс модуля — не сборка ядра"


def test_the_guard_sees_planted_bag_ports():
    many = "".join(f"    def m{i}(self) -> None: ...\n" for i in range(21))
    trees = planted(awgbot__agent__x___ports="from typing import Protocol\nimport typing\n"
                                             f"class Wide(Protocol):\n{many}"
                                             f"class Also(typing.Protocol):\n{many}    def one_more(self): ...\n"
                                             f"class Edge(Protocol):\n{many[:many.rindex('    def')]}"
                                             f"class Plain:\n{many}",
                    awgbot__agent__x__api=f"from typing import Protocol\nclass Api(Protocol):\n{many}")
    places = bag_ports(trees)
    assert [p.what for p in places] == ["Wide 21", "Also 22"], "ровно 20 методов, не протокол и сам договор — не мешки"
    listed = ["awgbot/agent/x/_ports.py Wide 21", "awgbot/agent/x/_ports.py Also 30", "awgbot/agent/x/_ports.py Gone 25"]
    grown, slack = bag_problems(places, listed)
    assert grown == [] and slack == ["awgbot/agent/x/_ports.py Also: методов стало 22 — запиши это число",
                                     "awgbot/agent/x/_ports.py Gone: методов стало 0 — сними строку"]
    grown, _ = bag_problems(places, ["awgbot/agent/x/_ports.py Wide 20"])
    assert grown == ["awgbot/agent/x/_ports.py Also: методов 22 — нового мешка в перечне нет",
                     "awgbot/agent/x/_ports.py Wide: методов 21 при записанных 20"]
