"""Сторож поля `os` событий агента: текст системы режется пределом события.

Поле вида `os_text` (`os`, `back_os`) каталог принимает не длиннее `OS_TEXT_MAX`, а текст системы в отказах
службы хоста и в записях агента живёт до предела отказа (`sys_text` по умолчанию) — вдвое длиннее. Место
выпуска, которое кладёт такой текст в событие без `sys_text(…, OS_TEXT_MAX)`, теряет событие целиком: каталог
его отвергает, и вместо «аплинк не применён: причина» администратор получает запасной шаблон. Короткий
подставной хвост в тестах модуля этого не показывает — поэтому правило стережётся по тексту агента.

Поле считается заполненным правильно, если в его значении есть вызов `sys_text(…, OS_TEXT_MAX)` или имя,
которое в той же функции получено таким вызовом. Не события: словарь деталей `ApiError(…)` (у отказа свой
предел) и запись `json.dumps(…)` в хранилище.
"""
from __future__ import annotations

import ast

from tests5.kit.arch import PKG

OS_KEYS = frozenset({"os", "back_os"})
NOT_EVENTS = frozenset({"ApiError", "dumps"})


def _name(f: ast.expr) -> str:
    return f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else ""


def _bounded_call(node: ast.AST) -> bool:
    return (isinstance(node, ast.Call) and _name(node.func) == "sys_text" and len(node.args) >= 2
            and isinstance(node.args[1], ast.Name) and node.args[1].id == "OS_TEXT_MAX")


def _key(node: ast.AST | None) -> bool:
    return isinstance(node, ast.Constant) and node.value in OS_KEYS


def _sites(tree: ast.AST) -> list[tuple[ast.AST, ast.expr]]:
    """Пары (функция или модуль, значение поля `os`/`back_os`) по всем формам заполнения."""
    out: list[tuple[ast.AST, ast.expr]] = []
    scopes: list[ast.AST] = [tree, *(n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)))]
    owner: dict[ast.AST, ast.AST] = {}
    for scope in scopes:                                   # ближайшая функция: внутренние перекрывают внешние
        for n in ast.walk(scope):
            owner[n] = scope
    skip: set[int] = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Call) and _name(n.func) in NOT_EVENTS:
            skip |= {id(a) for a in [*n.args, *(k.value for k in n.keywords)] if isinstance(a, ast.Dict)}
    for n in ast.walk(tree):
        if isinstance(n, ast.Assign):
            out += [(owner[n], n.value) for t in n.targets if isinstance(t, ast.Subscript) and _key(t.slice)]
        elif isinstance(n, ast.Dict) and id(n) not in skip:
            out += [(owner[n], v) for k, v in zip(n.keys, n.values) if _key(k)]
        elif isinstance(n, ast.Call):
            out += [(owner[n], k.value) for k in n.keywords if k.arg in OS_KEYS]
        elif isinstance(n, ast.Tuple) and len(n.elts) == 2 and _key(n.elts[0]):
            out.append((owner[n], n.elts[1]))
    return out


def _bounded(scope: ast.AST, value: ast.expr) -> bool:
    if any(_bounded_call(n) for n in ast.walk(value)):
        return True
    names = {n.id for n in ast.walk(value) if isinstance(n, ast.Name)}
    for n in ast.walk(scope):
        if not isinstance(n, ast.Assign):
            continue
        for t in n.targets:                                # `d = …` и `k, n, d = …, …, …`
            pairs = (zip(t.elts, n.value.elts) if isinstance(t, ast.Tuple) and isinstance(n.value, ast.Tuple)
                     else [(t, n.value)])
            if any(isinstance(a, ast.Name) and a.id in names and _bounded_call(v) for a, v in pairs):
                return True
    return False


def unbounded(src: str, where: str) -> list[str]:
    tree = ast.parse(src)
    return [f"{where}:{v.lineno}" for scope, v in _sites(tree) if not _bounded(scope, v)]


def test_every_event_os_field_of_the_agent_is_cut_to_the_event_limit():
    bad: list[str] = []
    seen = 0
    for path in sorted((PKG / "agent").rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        src = path.read_text(encoding="utf-8")
        seen += len(_sites(ast.parse(src)))
        bad += unbounded(src, str(path.relative_to(PKG)))
    assert seen >= 15, f"сторож видит {seen} мест поля os — смотрит не туда"
    assert not bad, "поле os события без sys_text(…, OS_TEXT_MAX):\n" + "\n".join(bad)


def test_planted_unbounded_os_fields_are_caught_and_bounded_ones_pass():
    planted = ('def f(e, put):\n    fields["os"] = e.detail\n    emit(x, os=e.text or None)\n'
               '    t = {"os": sys_text(e.d)}\n    for k, v in (("back_os", sys_text(put.d, 1000)),):\n        pass\n')
    assert unbounded(planted, "x.py") == ["x.py:2", "x.py:3", "x.py:4", "x.py:5"]
    fine = ('def f(e):\n    d = sys_text(e.d, OS_TEXT_MAX)\n    fields["os"] = d\n'
            '    k, o = e.k, sys_text(e.o, OS_TEXT_MAX)\n    out = {"os": o}\n'
            '    emit(x, os=sys_text(e.t or "", OS_TEXT_MAX) or None)\n'
            '    raise ApiError("failed", {"why": "x", "os": e.s[:64]})\n')
    assert unbounded(fine, "x.py") == []
