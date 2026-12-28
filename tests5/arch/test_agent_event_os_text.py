"""Сторож поля `os` событий агента: текст системы режется пределом события.

Поле вида `os_text` (`os`, `back_os`) каталог принимает не длиннее `OS_TEXT_MAX`, а текст системы в отказах
службы хоста и в записях агента живёт до предела отказа (`sys_text` по умолчанию) — вдвое длиннее. Место
выпуска, которое кладёт такой текст в событие без `sys_text(…, OS_TEXT_MAX)`, теряет событие целиком: каталог
его отвергает, и вместо «аплинк не применён: причина» администратор получает запасной шаблон. Короткий
подставной хвост в тестах модуля этого не показывает — поэтому правило стережётся по тексту агента.

Поле считается заполненным правильно, если каждая часть его значения ограничена: вызов
`sys_text(…, OS_TEXT_MAX)`, постоянное значение или имя, которое в той же функции получено только такими
вызовами (или постоянным значением вроде `None`). Части — обе стороны `or`/`and`, ветви `… if … else …`
(условие — не значение), подстановки f-строки; сырой хвост рядом с ограниченным (`d or e.raw`,
`f"{d}: {e.raw}"`) снимает ограничение, как и одно переприсваивание имени сырым текстом. Формы заполнения — присваивание по ключу, словарь,
именованный аргумент, пара `("os", …)`, `setdefault("os", …)`; ключ — строкой или именем, которому в модуле
присвоено `"os"`/`"back_os"` (или цикл по таким строкам). Не события: словарь деталей `ApiError(…)` (у отказа свой
предел) и запись `json.dumps(…)` в хранилище.
"""
from __future__ import annotations

import ast

from tests5.kit.arch import PKG, parsed

OS_KEYS = frozenset({"os", "back_os"})
NOT_EVENTS = frozenset({"ApiError", "dumps"})


def _name(f: ast.expr) -> str:
    return f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else ""


def _bounded_call(node: ast.AST) -> bool:
    return (isinstance(node, ast.Call) and _name(node.func) == "sys_text" and len(node.args) >= 2
            and isinstance(node.args[1], ast.Name) and node.args[1].id == "OS_TEXT_MAX")


def _os_const(node: ast.AST | None) -> bool:
    return isinstance(node, ast.Constant) and node.value in OS_KEYS


def _key_names(tree: ast.AST) -> set[str]:
    """Имена, которые держат ключ поля: `k = "os"`, `for k in ("os", …)`."""
    out: set[str] = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Assign) and _os_const(n.value):
            out |= {t.id for t in n.targets if isinstance(t, ast.Name)}
        elif (isinstance(n, (ast.For, ast.comprehension)) and isinstance(n.target, ast.Name)
              and isinstance(n.iter, (ast.Tuple, ast.List, ast.Set)) and any(_os_const(e) for e in n.iter.elts)):
            out.add(n.target.id)
    return out


def _sites(tree: ast.AST) -> list[tuple[ast.AST, ast.expr]]:
    """Пары (функция или модуль, значение поля `os`/`back_os`) по всем формам заполнения."""
    out: list[tuple[ast.AST, ast.expr]] = []
    names = _key_names(tree)

    def _key(node: ast.AST | None) -> bool:
        return _os_const(node) or (isinstance(node, ast.Name) and node.id in names)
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
            if _name(n.func) == "setdefault" and len(n.args) == 2 and _key(n.args[0]):
                out.append((owner[n], n.args[1]))
        elif isinstance(n, ast.Tuple) and len(n.elts) == 2 and _key(n.elts[0]):
            out.append((owner[n], n.elts[1]))
    return out


def _bounded(scope: ast.AST, value: ast.expr) -> bool:
    names = {n.id for n in ast.walk(value) if isinstance(n, ast.Name)}
    given: dict[str, list[ast.expr | None]] = {}          # имя → все значения, присвоенные ему в функции
    for n in ast.walk(scope):
        if isinstance(n, ast.Assign):
            for t in n.targets:                            # `d = …` и `k, n, d = …, …, …`
                pairs = (list(zip(t.elts, n.value.elts)) if isinstance(t, ast.Tuple) and isinstance(n.value, ast.Tuple)
                         else [(t, n.value)])
                for a, v in pairs:
                    if isinstance(a, ast.Name):
                        given.setdefault(a.id, []).append(v)
        elif isinstance(n, (ast.AugAssign, ast.AnnAssign)) and isinstance(n.target, ast.Name):
            given.setdefault(n.target.id, []).append(n.value if isinstance(n, ast.AnnAssign) else None)
    held = {x for x in names
            if given.get(x) and all(v is not None and (_bounded_call(v) or isinstance(v, ast.Constant))
                                    for v in given[x]) and any(v is not None and _bounded_call(v) for v in given[x])}
    return _part_bounded(value, held)


def _part_bounded(node: ast.expr, held: set[str]) -> bool:
    """Каждая часть значения ограничена: вызов предела, постоянное, имя из `held`."""
    if _bounded_call(node) or isinstance(node, ast.Constant):
        return True
    if isinstance(node, ast.Name):
        return node.id in held
    if isinstance(node, ast.BoolOp):
        return all(_part_bounded(v, held) for v in node.values)
    if isinstance(node, ast.IfExp):
        return _part_bounded(node.body, held) and _part_bounded(node.orelse, held)
    if isinstance(node, ast.JoinedStr):
        return all(_part_bounded(v.value if isinstance(v, ast.FormattedValue) else v, held) for v in node.values)
    return False


def unbounded(src: str, where: str) -> list[str]:
    tree = parsed(src)
    return [f"{where}:{v.lineno}" for scope, v in _sites(tree) if not _bounded(scope, v)]


def test_every_event_os_field_of_the_agent_is_cut_to_the_event_limit():
    bad: list[str] = []
    seen = 0
    for path in sorted((PKG / "agent").rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        src = path.read_text(encoding="utf-8")
        seen += len(_sites(parsed(src)))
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


def test_planted_setdefault_reassignment_and_key_variable_forms_are_caught():
    planted = ('def f(e, fields):\n    fields.setdefault("os", e.detail)\n'
               '    d = sys_text(e.d, OS_TEXT_MAX)\n    d = e.raw\n    emit(x, os=d)\n'
               '    key = "back_os"\n    fields[key] = e.text\n'
               '    for k in ("os",):\n        out = {k: e.more}\n')
    assert sorted(unbounded(planted, "x.py")) == ["x.py:2", "x.py:5", "x.py:7", "x.py:9"]
    mixed = ('def f(e):\n    d = sys_text(e.d, OS_TEXT_MAX)\n    emit(x, os=d or e.raw)\n'
             '    emit(x, os=f"{d}: {e.raw}")\n    emit(x, os=d if e.ok else e.raw)\n'
             '    emit(x, os=d if e.ok else None)\n    emit(x, os=f"{d}: {sys_text(e.t, OS_TEXT_MAX)}")\n')
    assert sorted(unbounded(mixed, "x.py")) == ["x.py:3", "x.py:4", "x.py:5"]
    fine = ('def f(e, fields):\n    fields.setdefault("os", sys_text(e.d, OS_TEXT_MAX))\n'
            '    d = None\n    if e.d:\n        d = sys_text(e.d, OS_TEXT_MAX)\n    emit(x, os=d)\n'
            '    key = "os"\n    fields[key] = sys_text(e.t, OS_TEXT_MAX)\n'
            '    fields.setdefault("reason", e.raw)\n')
    assert unbounded(fine, "x.py") == []
