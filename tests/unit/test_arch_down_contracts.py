"""Сторожа-потолки: договор модуля агента — единственная его поверхность; мимо него не прибавляется.

Три счёта по `awgbot/agent/**`:

- публичные методы исполнителя вне договора. У модуля с `api.py` исполнитель — класс, который
  сборка агента (`server.py`, `gwserver.py`) строит из файла рядом с договором (нет такого —
  класс из `ops.py`, нет и его — класс сборки из вложенного пакета); из нескольких берётся тот,
  чьи методы больше всего совпадают с `Api`.
  Публичный метод исполнителя, которого нет в `Api`, — теневой договор: сосед зовёт его через
  порт, а договор об этом не знает (`EXECUTORS`, по модулям). Отдельно — исполнители вложенных
  модулей без своего договора и прочие классы модуля, которые сборка кладёт атрибутом агента:
  их публичные методы сверяются с `Api` ближайшего договора вверх по каталогам (`PARTS`,
  по классам);
- закрытое между вложенными модулями: импорт из соседнего подпакета внутри `reserve`, `gw`,
  `slots`, `updates` чего угодно, кроме его `api`/`model`, — файла-не-договора или имени
  `_имя`. Правило «от чужого модуля — только договор» сторож импортов проверяет между
  модулями агента; внутри составного модуля подпакеты так же берут друг у друга внутренности.
  Закрытый перечень «файл → что (не договор|закрытое)» —
  `tests/fixtures/arch_down_nested_imports.txt`; файлы прямо в пакете модуля (его собственная
  сборка) не считаются;
- порты-мешки: протокол порта (класс `Protocol` вне `api.py`) больше чем с 20 методами.
  Такой порт — не «что модулю нужно от соседа», а весь сосед целиком. Закрытый перечень
  «файл Класс число» — `tests/fixtures/arch_down_bag_ports.txt`: число методов только убывает,
  новых мешков не появляется.

Цена ошибки: метод вне договора меняют как внутренний — и ломают соседа, о котором договор
молчит; подпакет, взявший закрытое у соседа, не даёт заменить ни один из них отдельно;
порт на полсотни методов нечем подменить в тесте и некуда перевесить при переезде соседа.
"""
from __future__ import annotations

import ast
from pathlib import PurePosixPath
from typing import Mapping

import pytest

from tests.archkit import ROOT, Place, closed_list_problems, data_lines, package_of, planted, product_trees
from tests.archkit import _base_tail, _relative

pytestmark = pytest.mark.unit

AGENT = "awgbot/agent/"
ASSEMBLY = ("awgbot/agent/server.py", "awgbot/agent/gwserver.py")
NESTED = ("reserve", "gw", "slots", "updates")
BAG = 20                                                # методов у порта: больше — мешок
NESTED_LIST = ROOT / "tests" / "fixtures" / "arch_down_nested_imports.txt"
BAGS_LIST = ROOT / "tests" / "fixtures" / "arch_down_bag_ports.txt"

# публичных методов исполнителя модуля, которых нет в его `Api`, — только вниз
EXECUTORS = {"access": 3, "backups": 33, "blocks": 2, "channels/telegram": 1, "configs": 1, "devices": 5,
             "firewall": 5, "health": 7, "migration": 10, "notify/mail": 4, "reserve": 4, "routing": 50,
             "sshaccess": 2, "subscription": 2, "traffic": 1}
# то же у классов, которые сборка кладёт атрибутом агента без своего договора («файл.Класс») — только вниз
PARTS = {"gw/attn.Attn": 5, "gw/attn.Shown": 3, "gw/cfg/ops.Cfg": 43, "gw/host/ops.Host": 24,
         "gw/join/ops.Join": 16, "gw/keep/ops.Keep": 22, "gw/lan/ops.Lan": 12, "gw/mon/ops.Mon": 16,
         "gw/own/ops.Own": 20, "gw/report/ops.Report": 13, "gw/reserve/ops.GwReserve": 47,
         "gw/ssh/ops.Ssh": 17, "gw/svc/ops.Svc": 8,
         "gw/upd/ops.Upd": 18, "settings/files.Files": 2, "slots/chan/ops.Chan": 48, "slots/join/ops.Join": 40,
         "slots/lanmap/ops.LanMap": 14, "slots/link/ops.Link": 39, "slots/mark/ops.Mark": 12,
         "slots/peers/ops.Peers": 10, "slots/rekey/ops.Rekey": 35, "slots/token/ops.Token": 11,
         "updates/fleet/ops.Fleet": 40, "updates/self/ops.SelfUpdate": 30,
         "updates/self/server.FleetOfStep": 5, "updates/self/server.ServerStep": 7}
NESTED_CEILING = 265                                    # строк перечня закрытого между вложенными модулями
BAGS_CEILING = 13                                       # портов-мешков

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


def _class(trees: Mapping[str, ast.Module], rel: str, name: str) -> ast.ClassDef | None:
    return next((n for n in trees[rel].body if isinstance(n, ast.ClassDef) and n.name == name), None)


def _file_of(trees: Mapping[str, ast.Module], module: str) -> str | None:
    base = module.replace(".", "/")
    return next((c for c in (f"{base}.py", f"{base}/__init__.py") if c in trees), None)


def built_classes(trees: Mapping[str, ast.Module]) -> set[tuple[str, str]]:
    """(файл, класс) агента, которые сборка строит в значении атрибута `self.<имя> = …`."""
    out = set()
    for rel in ASSEMBLY:
        tree = trees.get(rel)
        if tree is None:
            continue
        bound: dict[str, tuple[str, str]] = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                head = _relative("awgbot.agent", node.level, node.module) if node.level else (node.module or "")
                bound.update({a.asname or a.name: (head, a.name) for a in node.names})
        for node in ast.walk(tree):
            if not isinstance(node, (ast.Assign, ast.AnnAssign)) or node.value is None:
                continue
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            if not any(isinstance(t, ast.Attribute) and isinstance(t.value, ast.Name) and t.value.id == "self"
                       for t in targets):
                continue
            for call in ast.walk(node.value):
                if not isinstance(call, ast.Call):
                    continue
                f = call.func
                where = None
                if isinstance(f, ast.Name) and f.id in bound:                      # from … import Класс
                    where = (_file_of(trees, bound[f.id][0]), bound[f.id][1])
                elif isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) and f.value.id in bound:
                    module, name = bound[f.value.id]                               # from … import ops as x; x.Класс
                    where = (_file_of(trees, f"{module}.{name}"), f.attr)
                if where and where[0] and where[0].startswith(AGENT) and _class(trees, *where) is not None:
                    out.add((where[0], where[1]))
    return out


def _api_above(trees: Mapping[str, ast.Module], rel: str) -> str | None:
    folder = PurePosixPath(rel).parent
    while len(folder.parts) > 2:
        if f"{folder}/api.py" in trees:
            return f"{folder}/api.py"
        folder = folder.parent
    return None


def _api_methods(trees: Mapping[str, ast.Module], api: str) -> set[str]:
    cls = _class(trees, api, "Api")
    return public_methods(cls) if cls is not None else set()


def beyond_contract(trees: Mapping[str, ast.Module]) -> tuple[dict[str, list[str]], dict[str, list[str]]]:
    """(исполнители: модуль → методы вне `Api`; прочие классы сборки: «файл.Класс» → методы вне `Api`).
    Модуль — каталог договора от `awgbot/agent/`."""
    built = built_classes(trees)
    executors: dict[str, list[str]] = {}
    chosen: set[tuple[str, str]] = set()
    for api in sorted(r for r in trees if r.startswith(AGENT) and r.endswith("/api.py")):
        folder = api.rpartition("/")[0]
        contract = _api_methods(trees, api)
        near = [(rel, name) for rel, name in built if rel.rpartition("/")[0] == folder]
        if not near and f"{folder}/ops.py" in trees:
            near = [(f"{folder}/ops.py", n.name) for n in trees[f"{folder}/ops.py"].body if isinstance(n, ast.ClassDef)]
        if not near:                                         # исполнитель модуля лежит во вложенном пакете
            near = [(rel, name) for rel, name in built if rel.startswith(folder + "/")]
        scored = sorted(((len(public_methods(cls) & contract), rel, name)
                         for rel, name in near if (cls := _class(trees, rel, name)) is not None), reverse=True)
        if not scored:
            continue
        _, rel, name = scored[0]
        chosen.add((rel, name))
        cls = _class(trees, rel, name)
        assert cls is not None
        executors[folder[len(AGENT):]] = sorted(public_methods(cls) - contract)
    parts: dict[str, list[str]] = {}
    for rel, name in sorted(built - chosen):
        api = _api_above(trees, rel)
        cls = _class(trees, rel, name)
        if api is None or cls is None:
            continue
        parts[f"{rel[len(AGENT):-3]}.{name}"] = sorted(public_methods(cls) - _api_methods(trees, api))
    return executors, parts


def _count_problems(found: Mapping[str, list[str]], ceilings: Mapping[str, int]) -> tuple[str, str]:
    grown = [f"  {k}: стало {len(v)} при потолке {ceilings.get(k, 0)} — вне договора: {', '.join(v)}"
             for k, v in sorted(found.items()) if len(v) > ceilings.get(k, 0)]
    slack = [f"  {k}: стало меньше — опусти потолок до {len(found.get(k, ()))} (записано {c})"
             for k, c in sorted(ceilings.items()) if len(found.get(k, ())) < c]
    return "\n".join(grown), "\n".join(slack)


# ── закрытое между вложенными модулями ──────────────────────────────────────

def _private(name: str) -> bool:
    return name.startswith("_") and not name.startswith("__")


def nested_imports(trees: Mapping[str, ast.Module], modules: tuple[str, ...] = NESTED) -> list[Place]:
    """`from awgbot.agent.<модуль>.<сосед>… import имя` из подпакета того же модуля мимо договора соседа.
    «Что» места — `полное.имя (не договор|закрытое)`."""
    folders = {r.rpartition("/")[0] for r in trees}
    out = []
    for rel, tree in trees.items():
        bits = rel.split("/")
        if not (rel.startswith(AGENT) and len(bits) >= 5 and bits[2] in modules):
            continue
        pkg = package_of(ROOT / rel, ROOT)
        for node in ast.walk(tree):
            if not isinstance(node, ast.ImportFrom):
                continue
            head = (_relative(pkg, node.level, node.module) if node.level else (node.module or "")).split(".")
            if head[:3] != ["awgbot", "agent", bits[2]]:
                continue
            for a in node.names:
                full = [*head, a.name]
                if full[3] == bits[3] or f"{AGENT}{bits[2]}/{full[3]}" not in folders:
                    continue                                 # свой подпакет или файл самого модуля
                is_module = _file_of(trees, ".".join(full)) is not None
                path = full[4:] if is_module else head[4:]   # файлы внутри соседа до договора
                closed = any(_private(seg) for seg in path) or (not is_module and _private(a.name))
                if closed or not path or path[-1] not in ("api", "model"):
                    out.append(Place(rel, node.lineno, f"{'.'.join(full)} ({'закрытое' if closed else 'не договор'})"))
    return out


def nested_lines(places: list[Place]) -> set[str]:
    return {f"{p.file} → {p.what}" for p in places}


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
    executors, _ = beyond_contract(product_trees())
    grown, slack = _count_problems(executors, EXECUTORS)
    assert not grown, ("публичный метод исполнителя, которого нет в `Api` модуля, — теневой договор; "
                       "нужен соседу — впиши в договор, не нужен — закрой `_`:\n" + grown)
    assert not slack, slack


def test_public_methods_of_built_classes_without_a_contract_only_go_down():
    _, parts = beyond_contract(product_trees())
    grown, slack = _count_problems(parts, PARTS)
    assert not grown, ("класс, который сборка кладёт атрибутом агента, отдаёт публичные методы мимо `Api` "
                       "своего модуля:\n" + grown)
    assert not slack, slack


def test_every_agent_contract_has_an_executor_the_guard_can_find():
    """Договор без найденного исполнителя сторож молча не сверял бы вовсе."""
    trees = product_trees()
    executors, _ = beyond_contract(trees)
    apis = {r.rpartition("/")[0][len(AGENT):] for r in trees if r.startswith(AGENT) and r.endswith("/api.py")}
    assert apis - set(executors) == set(), f"у договора не найден исполнитель: {sorted(apis - set(executors))}"


def test_private_imports_between_nested_modules_are_a_closed_list():
    found = nested_lines(nested_imports(product_trees()))
    grown, gone = closed_list_problems(found, NESTED_LIST, NESTED_CEILING)
    assert not grown, ("подпакет составного модуля берёт у соседнего не договор — от соседа только "
                       "`api` и `model`:\n" + grown)
    assert not gone, gone


def test_bag_ports_are_a_closed_list_and_only_get_thinner():
    listed = data_lines(BAGS_LIST)
    grown, slack = bag_problems(bag_ports(product_trees()), listed)
    assert not grown, (f"порт больше чем с {BAG} методами — не порт, а весь сосед; новому порту — только то, "
                       "что модулю нужно:\n  " + "\n  ".join(grown))
    assert not slack, "порт похудел — поправь tests/fixtures/arch_down_bag_ports.txt:\n  " + "\n  ".join(slack)
    assert len(listed) <= BAGS_CEILING, f"мешков в перечне {len(listed)} при потолке {BAGS_CEILING}"
    assert len(listed) == BAGS_CEILING, f"мешков стало меньше — опусти потолок до {len(listed)}"


# ── сторож видит подложенное ────────────────────────────────────────────────

_API = ("from typing import Protocol\n"
        "class Api(Protocol):\n    def get(self, n: int) -> int: ...\n    def put(self, n: int) -> None: ...\n")


def test_the_guard_sees_planted_methods_beyond_the_contract():
    trees = planted(
        awgbot__agent__server="from awgbot.agent.x import ops as x_ops\nfrom awgbot.agent.x.sub.ops import Sub\n"
                              "from awgbot.agent.x.ops import Helper\nfrom awgbot.agent.kernel.db import Kernel\n"
                              "class Agent:\n    def __init__(self, kernel):\n        self.kernel = Kernel()\n"
                              "        self.sub = Sub(kernel)\n"
                              "        self.x = None if kernel is None else x_ops.X(kernel, sub=self.sub, h=Helper())\n",
        awgbot__agent__kernel__db="class Kernel:\n    def read(self): ...\n",
        awgbot__agent__x__api=_API,
        awgbot__agent__x__ops="class Helper:\n    def get(self, n): ...\n    def aside(self): ...\n"
                              "class X:\n    LIMIT = 3\n    def get(self, n): ...\n    def put(self, n): ...\n"
                              "    def shadow(self): ...\n    def _own(self): ...\n    alias = _impl\n",
        awgbot__agent__x__sub__ops="class Sub:\n    def put(self, n): ...\n    def inner(self): ...\n",
        awgbot__agent__y__api=_API,
        awgbot__agent__y__ops="class Y:\n    def get(self, n): ...\n    def put(self, n): ...\n")
    executors, parts = beyond_contract(trees)
    assert executors == {"x": ["alias", "shadow"], "y": []}, "исполнитель — класс с наибольшим совпадением с Api"
    assert parts == {"x/ops.Helper": ["aside"], "x/sub/ops.Sub": ["inner"]}, "ядро без договора не сверяется"
    grown, slack = _count_problems(executors, {"x": 1, "y": 0, "z": 2})
    assert "x: стало 2 при потолке 1 — вне договора: alias, shadow" in grown
    assert slack == "  z: стало меньше — опусти потолок до 0 (записано 2)"


def test_the_guard_sees_planted_imports_between_nested_modules():
    trees = planted(
        awgbot__agent__gw__api="", awgbot__agent__gw__ops="", awgbot__agent__gw__host__api="",
        awgbot__agent__gw__host__model="", awgbot__agent__gw__host__keys="", awgbot__agent__gw__host___ports="",
        awgbot__agent__gw__host__sub__model="", awgbot__agent__gw__lan___own="", awgbot__agent__slots__x__a="",
        awgbot__agent__devices__ops="",
        awgbot__agent__gw__lan__a="from awgbot.agent.gw.host.keys import log\n"                       # не договор
                                  "from awgbot.agent.gw.host import keys, model\n"                    # keys — не договор
                                  "from awgbot.agent.gw.host._ports import Check\n"                   # закрытое
                                  "from awgbot.agent.gw.host.model import _Row, Row\n"                # _Row — закрытое
                                  "from ..host import _ports\n"                                       # закрытое
                                  "from awgbot.agent.gw import host\n"                               # пакет соседа целиком
                                  "from awgbot.agent.gw.host.api import Api\n"
                                  "from awgbot.agent.gw.host.sub.model import Kind\n"
                                  "from awgbot.agent.gw.lan._own import mine\n"                       # свой подпакет
                                  "from awgbot.agent.gw.ops import Gw\n"                              # файл модуля
                                  "from awgbot.agent.slots.x.a import other\n"                        # чужой модуль
                                  "from awgbot.agent.devices.ops import Devices\n",
        awgbot__agent__gw__top="from awgbot.agent.gw.host.keys import log\n",                         # сборка модуля
        awgbot__agent__users__sub__a="from awgbot.agent.users.other._x import y\n")                   # не составной
    assert sorted(nested_lines(nested_imports(trees))) == [
        "awgbot/agent/gw/lan/a.py → awgbot.agent.gw.host (не договор)",
        "awgbot/agent/gw/lan/a.py → awgbot.agent.gw.host._ports (закрытое)",
        "awgbot/agent/gw/lan/a.py → awgbot.agent.gw.host._ports.Check (закрытое)",
        "awgbot/agent/gw/lan/a.py → awgbot.agent.gw.host.keys (не договор)",
        "awgbot/agent/gw/lan/a.py → awgbot.agent.gw.host.keys.log (не договор)",
        "awgbot/agent/gw/lan/a.py → awgbot.agent.gw.host.model._Row (закрытое)"]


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
