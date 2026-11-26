"""Сторож «роль гостя судит только срез резерва».

Гостевой экземпляр — дело среза резерва. Вне среза (`awgbot/**` без корней описи
`tests5/kit/plugin.py`) код не сравнивает роль с `"guest"` (`==`, `!=`, `in`, `not in`,
`match … case "guest"`) и не объявляет `SERVED["guest"]` — операции гостя в договоре модуля
(`SERVED = {…, "guest": …}`, `dict(guest=…)`, `SERVED["guest"] = …`). Чтение
`api.SERVED["guest"]` — не объявление. Роль — имя `role`/`_role`, атрибут `.role`/`._role`,
`x["role"]`, `x.get("role")`; `kind == "guest"` держателей профилей и `Literal[…]` — не роль.

Закрытый перечень «файл → что» (×N — мест в файле больше одного; у прежнего слоя —
«(прежний слой)») — `plugin_guest_role.txt` рядом; он только убывает, потолок — `CEILING`.

Цена ошибки: без резерва в поставке роль гостя остаётся разбросанной по модулям, и каждый
из них знает о части, которой может не быть.
"""
from __future__ import annotations

import ast
from collections import Counter
from typing import Mapping

from tests5.kit import plugin
from tests5.kit.arch import ROOT, closed_list_problems, planted, product_trees

LIST = ROOT / "tests5" / "arch" / "plugin_guest_role.txt"
CEILING = 28                                            # строк перечня
SERVED = 'SERVED["guest"]'
COMPARE = 'сравнение роли с "guest"'
ROLE = frozenset({"role", "_role"})


def _is_role(e: ast.expr) -> bool:
    if isinstance(e, ast.Name):
        return e.id in ROLE
    if isinstance(e, ast.Attribute):
        return e.attr in ROLE
    if isinstance(e, ast.Subscript):
        return isinstance(e.slice, ast.Constant) and e.slice.value == "role"
    if isinstance(e, ast.Call):
        return (isinstance(e.func, ast.Attribute) and e.func.attr == "get" and bool(e.args)
                and isinstance(e.args[0], ast.Constant) and e.args[0].value == "role")
    return False


def _has_guest(e: ast.expr) -> bool:
    if isinstance(e, ast.Constant):
        return e.value == "guest"
    if isinstance(e, (ast.Tuple, ast.Set, ast.List)):
        return any(_has_guest(x) for x in e.elts)
    return False


def _served_keys(value: ast.expr | None) -> int:
    if isinstance(value, ast.Dict):
        return sum(1 for k in value.keys if isinstance(k, ast.Constant) and k.value == "guest")
    if isinstance(value, ast.Call) and isinstance(value.func, ast.Name) and value.func.id == "dict":
        return sum(1 for k in value.keywords if k.arg == "guest")
    return 0


def _places(tree: ast.Module) -> list[str]:
    out: list[str] = []
    for n in ast.walk(tree):
        if isinstance(n, ast.Compare):
            ops = [n.left, *n.comparators]
            if any(_is_role(o) for o in ops) and any(_has_guest(o) for o in ops):
                out.append(COMPARE)
        elif isinstance(n, ast.Match) and _is_role(n.subject):
            out += [COMPARE for c in n.cases
                    if any(isinstance(x, ast.MatchValue) and _has_guest(x.value) for x in ast.walk(c.pattern))]
        elif isinstance(n, (ast.Assign, ast.AnnAssign)):
            targets = n.targets if isinstance(n, ast.Assign) else [n.target]
            for t in targets:
                if isinstance(t, ast.Name) and t.id == "SERVED":
                    out += [SERVED] * _served_keys(n.value)
                elif (isinstance(t, ast.Subscript) and isinstance(t.value, ast.Name) and t.value.id == "SERVED"
                      and isinstance(t.slice, ast.Constant) and t.slice.value == "guest"):
                    out.append(SERVED)
    return out


def guest_lines(trees: Mapping[str, ast.Module], *, skip_slice: bool = True) -> set[str]:
    out = set()
    for rel, tree in trees.items():
        if skip_slice and plugin.in_slice(rel):
            continue
        for what, n in Counter(_places(tree)).items():
            out.add(f"{rel} → {what}" + (f" ×{n}" if n > 1 else "") + (" (прежний слой)" if plugin.legacy(rel) else ""))
    return out


def test_nothing_new_beyond_the_closed_list():
    grown, _ = closed_list_problems(guest_lines(product_trees()), LIST, CEILING)
    assert not grown, "роль гостя вне среза резерва:\n" + grown


def test_the_list_is_within_its_ceiling_and_holds_no_removed_places():
    _, gone = closed_list_problems(guest_lines(product_trees()), LIST, CEILING)
    assert not gone, gone
    head = LIST.read_text(encoding="utf-8").splitlines()[:3]
    assert all(ln.startswith("#") for ln in head), "у перечня нет шапки о правиле"


def test_the_guard_sees_every_form_of_the_guest_role(monkeypatch):
    monkeypatch.setattr(plugin, "LEGACY", ("awgbot/bot/",))
    trees = planted(
        awgbot__agent__x__a="if role == 'guest': pass\n",
        awgbot__agent__x__b="if self._role != 'guest': pass\n",
        awgbot__agent__x__c="if base.role == 'guest': pass\n",
        awgbot__agent__x__d="if _role == 'guest': pass\n",
        awgbot__agent__x__e="if row['role'] == 'guest': pass\n",
        awgbot__agent__x__f="if row.get('role') != 'guest': pass\n",
        awgbot__agent__x__g="if 'guest' == role: pass\n",
        awgbot__agent__x__h="if role in ('server', 'guest'): pass\nif role not in {'guest'}: pass\n",
        awgbot__agent__x__i="match base.role:\n    case 'guest':\n        pass\n    case _:\n        pass\n",
        awgbot__agent__x__api="SERVED = {'server': 1, 'guest': 2}\n",
        awgbot__agent__y__api="from typing import Final\nSERVED: Final = {'guest': 2}\n",
        awgbot__agent__z__api="SERVED = dict(server=1, guest=2)\n",
        awgbot__agent__w__api="SERVED = {}\nSERVED['guest'] = 2\n",
        awgbot__bot__routers="if role == 'guest': pass\n")
    assert sorted(guest_lines(trees)) == [
        'awgbot/agent/w/api.py → SERVED["guest"]',
        'awgbot/agent/x/a.py → сравнение роли с "guest"',
        'awgbot/agent/x/api.py → SERVED["guest"]',
        'awgbot/agent/x/b.py → сравнение роли с "guest"',
        'awgbot/agent/x/c.py → сравнение роли с "guest"',
        'awgbot/agent/x/d.py → сравнение роли с "guest"',
        'awgbot/agent/x/e.py → сравнение роли с "guest"',
        'awgbot/agent/x/f.py → сравнение роли с "guest"',
        'awgbot/agent/x/g.py → сравнение роли с "guest"',
        'awgbot/agent/x/h.py → сравнение роли с "guest" ×2',
        'awgbot/agent/x/i.py → сравнение роли с "guest"',
        'awgbot/agent/y/api.py → SERVED["guest"]',
        'awgbot/agent/z/api.py → SERVED["guest"]',
        'awgbot/bot/routers.py → сравнение роли с "guest" (прежний слой)']


def test_the_guard_leaves_alone_holder_kinds_literals_reads_and_the_slice():
    trees = planted(
        awgbot__agent__users__ops="if row.kind == 'guest': pass\nif kind == 'guest': pass\n",
        awgbot__agent__kernel__wiring="from typing import Literal\nRole = Literal['server', 'gateway', 'guest']\n",
        awgbot__agent__routing__model="from typing import Final\nGUEST: Final = 'guest'\n",
        awgbot__agent__peers__a="from awgbot.agent.reserve import api\nops = api.SERVED['guest']\n"
                                "OTHER = {'guest': 1}\n",
        awgbot__agent__reserve__api="SERVED = {'server': 1, 'guest': 2}\nif role == 'guest': pass\n")
    assert guest_lines(trees) == set()


def test_the_guard_is_not_green_by_emptiness():
    """Без пропуска среза разбор находит объявление гостя в договоре самого резерва."""
    assert 'awgbot/agent/reserve/api.py → SERVED["guest"]' in guest_lines(product_trees(), skip_slice=False)
