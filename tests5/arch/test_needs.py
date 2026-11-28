"""Сторож «нужды отдельно»: договор модуля агента и его порты лежат в разных файлах.

`api.py` модуля агента (и вложенного модуля) — договор: протокол `Api`, его части (базы `Api` в том же файле:
у `firewall` — `Inbound` и `Table`, у `peers` — `Service` и `Ifaces`; их исполняет сам модуль и отдаёт сборка
половиной договора), протоколы, чьи методы — операции провода (`@read` / `@act`: договор с другим процессом,
`channels.telegram.Ui` исполняет бот), и типы договора. Протокол без операций, которого модуль ждёт от других
(порт: исполнение — `serves.py` соседа, привязка `Bind` — в сборке), лежит в `needs.py` рядом. В `needs.py` нет ни
`Api`, ни операций провода: это не договор провода, сторожа провода его не смотрят; `needs.py` без `api.py` рядом —
порты без модуля.

Исключение по смыслу — `PROVIDED`: протокол, который модуль отдаёт сам, но не частью `Api` и не операциями провода.

Цена ошибки: порт в `api.py` выглядит обещанием модуля, хотя исполняет его сосед, — договор модуля читается
вперемешку с тем, что он ждёт, и при переезде соседа неясно, что из файла уходит вместе с ним.
"""
from __future__ import annotations

import ast
from typing import Mapping

from tests5.kit.arch import planted, product_trees

AGENT = "awgbot/agent/"
# (файл, протокол) → почему он в `api.py`, хотя не часть `Api` и без операций провода
PROVIDED: dict[tuple[str, str], str] = {
    ("awgbot/agent/access/api.py", "Guard"):
        "проверки прав диспетчеру: исполняет сам access (`access/guard.py`), отдаёт сборка `access/build.py::guard`",
}
OPS = frozenset({"read", "act"})


def _base_name(b: ast.expr) -> str:
    return b.id if isinstance(b, ast.Name) else b.attr if isinstance(b, ast.Attribute) else ""


def _is_protocol(cls: ast.ClassDef) -> bool:
    return any(_base_name(b) == "Protocol" for b in cls.bases)


def _has_ops(cls: ast.ClassDef) -> bool:
    for fn in cls.body:
        if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for d in fn.decorator_list:
                if _base_name(d.func if isinstance(d, ast.Call) else d) in OPS:
                    return True
    return False


def _classes(tree: ast.Module) -> list[ast.ClassDef]:
    return [n for n in tree.body if isinstance(n, ast.ClassDef)]


def misplaced(trees: Mapping[str, ast.Module], provided: Mapping[tuple[str, str], str] = PROVIDED) -> list[str]:
    """Нарушения обычая по файлам `api.py` и `needs.py` агента; пусто — обычай держится."""
    found: list[str] = []
    seen: set[tuple[str, str]] = set()
    for rel, tree in sorted(trees.items()):
        if not rel.startswith(AGENT):
            continue
        if rel.endswith("/api.py"):
            classes = _classes(tree)
            parts = {_base_name(b) for c in classes if c.name == "Api" for b in c.bases} - {"Protocol"}
            for c in classes:
                if not _is_protocol(c) or c.name == "Api" or c.name in parts or _has_ops(c):
                    continue
                if (rel, c.name) in provided:
                    seen.add((rel, c.name))
                    continue
                found.append(f"{rel}: {c.name} — порт модуля, его место — needs.py рядом")
        elif rel.endswith("/needs.py"):
            if rel.removesuffix("needs.py") + "api.py" not in trees:
                found.append(f"{rel}: рядом нет api.py — порты без модуля")
            for c in _classes(tree):
                if c.name == "Api" or (_is_protocol(c) and _has_ops(c)):
                    found.append(f"{rel}: {c.name} — договор, его место — api.py")
    found += [f"{rel}: {name} — в PROVIDED, но такого протокола там больше нет — сними строку"
              for rel, name in sorted(set(provided) - seen)]
    return found


def test_ports_of_agent_modules_live_in_needs():
    found = misplaced(product_trees())
    assert not found, "договор модуля — api.py, его порты — needs.py:\n" + "\n".join(found)


def test_the_walk_sees_the_needs_of_the_agent():
    trees = product_trees()
    needs = {rel: [c for c in _classes(t) if _is_protocol(c)] for rel, t in trees.items()
             if rel.startswith(AGENT) and rel.endswith("/needs.py")}
    assert len(needs) >= 16 and sum(map(len, needs.values())) >= 25, "обход не видит портов модулей агента"
    assert all(needs.values()), "needs.py без протоколов — обход читает не то"


def test_the_guard_sees_planted_ports_and_lets_the_contract_be():
    ops = "from awgbot.proto.ops import act, read\n"
    trees = planted(
        awgbot__agent__x__api=ops + "from typing import Protocol\nimport typing\n"
                                    "class Half(Protocol):\n    def a(self) -> None: ...\n"
                                    "class Api(Half, Protocol):\n    @read\n    def b(self) -> int: ...\n"
                                    "class Wire(Protocol):\n    @act(time='script')\n    def c(self) -> None: ...\n"
                                    "class Given(Protocol):\n    def d(self) -> None: ...\n"
                                    "class Port(typing.Protocol):\n    def e(self) -> None: ...\n"
                                    "class Plain:\n    def f(self) -> None: ...\n",
        awgbot__agent__x__needs=ops + "from typing import Protocol\n"
                                      "class Fine(Protocol):\n    def g(self) -> None: ...\n"
                                      "class Api(Protocol):\n    def h(self) -> None: ...\n"
                                      "class Op(Protocol):\n    @read\n    def i(self) -> int: ...\n",
        awgbot__agent__y__needs="from typing import Protocol\nclass Lost(Protocol):\n    def j(self) -> None: ...\n",
    )
    given = {("awgbot/agent/x/api.py", "Given"): "отдаёт сам", ("awgbot/agent/x/api.py", "Gone"): "снят"}
    assert misplaced(trees, given) == [
        "awgbot/agent/x/api.py: Port — порт модуля, его место — needs.py рядом",
        "awgbot/agent/x/needs.py: Api — договор, его место — api.py",
        "awgbot/agent/x/needs.py: Op — договор, его место — api.py",
        "awgbot/agent/y/needs.py: рядом нет api.py — порты без модуля",
        "awgbot/agent/x/api.py: Gone — в PROVIDED, но такого протокола там больше нет — сними строку",
    ]
    assert "awgbot/agent/x/api.py: Given — порт модуля, его место — needs.py рядом" in misplaced(trees, {}), \
        "без строки PROVIDED отданный модулем протокол — тоже порт"
