"""Разбор дерева: какие поля код пишет в запись состояния резерва (`rsv_out`, `rsv_in`).

Запись — вызовом смены состояния или шага (`reserve_set_out`, `_out_step`, `_out_cas`, …) и
`rsv_update("<ключ>", …)` (в том числе переданным функцией: `to_thread(svc.rsv_update, "<ключ>", …)`);
поля — именованные аргументы, ключи словаря под `**{…}` (и обеих ветвей `**(… if … else …)`);
словарь, целиком положенный `rsv_put("<ключ>", cur)`, — его `cur.update(…)` и `cur["…"] = …` в той же
функции. Распаковка имени (`**EPISODE_RESET`) — не поле: перечни сторож сверяет сам.
"""
from __future__ import annotations

import ast
from pathlib import Path
from typing import Iterable

NOT_FIELDS = frozenset({"to"})                     # `_out_cas(to=…)` — новое состояние, не поле записи


def _name(fn: ast.expr) -> str:
    return fn.attr if isinstance(fn, ast.Attribute) else getattr(fn, "id", "")


def _const(node: ast.expr | None) -> object:
    return node.value if isinstance(node, ast.Constant) else None


def _dict_keys(node: ast.expr) -> Iterable[str]:
    if isinstance(node, ast.IfExp):
        yield from _dict_keys(node.body)
        yield from _dict_keys(node.orelse)
    elif isinstance(node, ast.Dict):
        for k, v in zip(node.keys, node.values):
            if k is None:
                yield from _dict_keys(v)
            elif isinstance(_const(k), str):
                yield str(_const(k))


def _call_fields(node: ast.Call) -> Iterable[str]:
    for kw in node.keywords:
        if kw.arg:
            if kw.arg not in NOT_FIELDS:
                yield kw.arg
        else:
            yield from _dict_keys(kw.value)


def _writes(node: ast.Call, key: str, setters: frozenset[str]) -> bool:
    name = _name(node.func)
    if name in setters:
        return True
    if name == "rsv_update" and node.args and _const(node.args[0]) == key:
        return True
    # функцией: to_thread(svc.rsv_update, "<ключ>", …), call(services.rsv_update, "<ключ>", …)
    return len(node.args) >= 2 and _name(node.args[0]) == "rsv_update" and _const(node.args[1]) == key


def _put_whole(fn: ast.AST, key: str) -> set[str]:
    """Имена словарей, которые функция кладёт в запись целиком: `rsv_put("<ключ>", cur)`."""
    out = set()
    for node in ast.walk(fn):
        if isinstance(node, ast.Call) and _name(node.func) == "rsv_put" and len(node.args) == 2 \
                and _const(node.args[0]) == key and isinstance(node.args[1], ast.Name):
            out.add(node.args[1].id)
    return out


def written(paths: Iterable[Path], key: str, setters: Iterable[str], root: Path) -> dict[str, str]:
    """Поле → первое место записи («путь:строка»)."""
    sets = frozenset(setters)
    found: dict[str, str] = {}
    for path in sorted(paths):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        where = str(path.relative_to(root))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and _writes(node, key, sets):
                for f in _call_fields(node):
                    found.setdefault(f, f"{where}:{node.lineno}")
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                whole = _put_whole(node, key)
                for sub in ast.walk(node) if whole else ():
                    if isinstance(sub, ast.Call) and isinstance(sub.func, ast.Attribute) and sub.func.attr == "update" \
                            and isinstance(sub.func.value, ast.Name) and sub.func.value.id in whole:
                        for f in _call_fields(sub):
                            found.setdefault(f, f"{where}:{sub.lineno}")
                        for arg in sub.args:
                            for f in _dict_keys(arg):
                                found.setdefault(f, f"{where}:{sub.lineno}")
                    if isinstance(sub, ast.Assign):
                        for t in sub.targets:
                            if isinstance(t, ast.Subscript) and isinstance(t.value, ast.Name) and t.value.id in whole \
                                    and isinstance(_const(t.slice), str):
                                found.setdefault(str(_const(t.slice)), f"{where}:{sub.lineno}")
    return found
