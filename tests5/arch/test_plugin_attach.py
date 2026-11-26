"""Сторож «исполнения ответов резерва ставит только их место привязки».

Модуль исполнений части резерва (`serves`) берёт только его место привязки из таблицы
`ATTACH` описи `tests5/kit/plugin.py` — попарно: место привязки сервера не берёт исполнения
шлюза. Внутри среза правило то же. Импорт без создания — тоже нарушение: модулю исполнений
некого обслуживать, кроме привязки. Тесты не разбираются: обвязка среза собирает части сама,
а вне среза импорт корня запрещает сторож импортов.

Закрытый перечень «файл → модуль serves» — `plugin_attach.txt` рядом; он только убывает,
потолок — `CEILING`.

Цена ошибки: исполнения, поставленные в двух местах, не снимаются вместе с частью, и прогон
без резерва ломается там, где о привязке никто не знает.
"""
from __future__ import annotations

import ast
from typing import Mapping

from tests5.kit import plugin
from tests5.kit.arch import ROOT, closed_list_problems, imports_of, known_of, module_of, planted, product_trees

LIST = ROOT / "tests5" / "arch" / "plugin_attach.txt"
CEILING = 1                                             # строк перечня
SERVES = frozenset(plugin.ATTACH.values())


def _serves_of(target: str) -> str | None:
    return next((s for s in SERVES if target == s or target.startswith(s + ".")), None)


def attach_lines(trees: Mapping[str, ast.Module]) -> set[str]:
    known = known_of(trees)
    out = set()
    for rel, tree in trees.items():
        me = module_of(rel)
        for imp in imports_of(rel, tree, known, lambda t: _serves_of(t) is not None):
            s = _serves_of(imp.target)
            if s is None or me == s or me.startswith(s + ".") or plugin.ATTACH.get(rel) == s:
                continue
            out.add(f"{rel} → {s}")
    return out


def test_nothing_new_beyond_the_closed_list():
    grown, _ = closed_list_problems(attach_lines(product_trees()), LIST, CEILING)
    assert not grown, "исполнения резерва взяты не местом привязки:\n" + grown


def test_the_list_is_within_its_ceiling_and_holds_no_removed_imports():
    _, gone = closed_list_problems(attach_lines(product_trees()), LIST, CEILING)
    assert not gone, gone
    head = LIST.read_text(encoding="utf-8").splitlines()[:3]
    assert all(ln.startswith("#") for ln in head), "у перечня нет шапки о правиле"


_SERVES = dict(awgbot__agent__gw__reserve__serves="class Part: ...\n",
               awgbot__agent__reserve__serves="class Part: ...\n",
               awgbot__agent__gw__cfg__serves="class Part: ...\n")


def test_the_guard_sees_every_way_of_taking_the_serves():
    trees = planted(
        **_SERVES,
        awgbot__agent__x__a="from awgbot.agent.gw.reserve import serves\n",
        awgbot__agent__x__b="from awgbot.agent.gw.reserve.serves import Part\n",
        awgbot__agent__x__c="import awgbot.agent.reserve.serves as s\n",
        awgbot__agent__x__d="from awgbot.agent.gw import reserve\npart = reserve.serves.Part(None)\n",
        awgbot__agent__gw__reserve__build="from .serves import Part\n",
        awgbot__agent__roles__reserve="from awgbot.agent.gw.reserve import serves\n"
                                      "from awgbot.agent.reserve import serves as own\n")
    assert sorted(attach_lines(trees)) == [
        "awgbot/agent/gw/reserve/build.py → awgbot.agent.gw.reserve.serves",
        "awgbot/agent/roles/reserve.py → awgbot.agent.gw.reserve.serves",
        "awgbot/agent/x/a.py → awgbot.agent.gw.reserve.serves",
        "awgbot/agent/x/b.py → awgbot.agent.gw.reserve.serves",
        "awgbot/agent/x/c.py → awgbot.agent.reserve.serves",
        "awgbot/agent/x/d.py → awgbot.agent.gw.reserve.serves"]


def test_the_guard_leaves_alone_the_attach_places_the_serves_itself_and_other_serves():
    trees = planted(
        **_SERVES,
        awgbot__agent__roles__gw_reserve="from awgbot.agent.gw.reserve import serves\n",
        awgbot__agent__roles__reserve="from awgbot.agent.reserve import serves\n",
        awgbot__agent__x__a='"""Порт исполняет reserve_serves.Fence."""\n'
                            "from awgbot.agent.gw.cfg import serves\n")
    trees["awgbot/agent/gw/reserve/serves.py"] = ast.parse("from . import serves as me\nclass Part: ...\n")
    assert attach_lines(trees) == set()


def test_the_guard_is_not_green_by_emptiness():
    """В дереве есть модуль исполнений части с классами — сторожу есть что судить."""
    trees = product_trees()
    present = [s for s in SERVES if s.replace(".", "/") + ".py" in trees]
    assert present, "ни одного модуля исполнений резерва нет в дереве"
    for s in present:
        tree = trees[s.replace(".", "/") + ".py"]
        assert any(isinstance(n, ast.ClassDef) for n in tree.body), f"в {s} нет классов исполнений"
