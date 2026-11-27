"""Сторож «корень среза резерва вне среза не импортируют».

Срез резерва — корни кода и каталоги его тестов из описи `tests5/kit/plugin.py`. Файл вне
среза (продукт `awgbot/**` и тесты `tests5/**`) не берёт модуль под корнем среза ни прямым
импортом, ни отложенным (в теле функции, под `TYPE_CHECKING`), ни строкой (`import_module`,
`__import__`, `importorskip`, `setattr`/`patch` с путём), ни цепочкой атрибутов от
связанного имени. Будущий корень (его ещё нет в дереве) — тоже корень.

Закрытый перечень «файл → модуль цели» — `plugin_imports.txt` рядом; у файла прежнего
слоя — пометка «(прежний слой)». Перечень только убывает, потолок — `CEILING`.
Постоянные места с причиной — таблица `SHARED` описи: их нет в перечне, и каждое из них
обязано находиться в дереве.

Цена ошибки: прогон без резерва падает на импорте, а часть резерва не снять одним местом.
"""
from __future__ import annotations

import ast
import functools
from typing import Iterable, Mapping

from tests5.kit import plugin
from tests5.kit.arch import (ROOT, closed_list_problems, data_lines, imports_of, known_of, planted, product_trees,
                             suite_trees)

LIST = ROOT / "tests5" / "arch" / "plugin_imports.txt"
CEILING = 45                                            # строк перечня
OLD = " (прежний слой)"


def _rooted(target: str) -> bool:
    return plugin.root_of(target) is not None


def root_imports(trees: Mapping[str, ast.Module], *, skip_slice: bool = True) -> set[str]:
    """Пары «файл → модуль цели» каждого импорта корня среза; файлы среза пропускаются."""
    known = known_of(trees)
    return {f"{rel} → {imp.target}" for rel, tree in trees.items()
            if not (skip_slice and plugin.in_slice(rel))
            for imp in imports_of(rel, tree, known, _rooted)}


def listed_lines(pairs: Iterable[str]) -> set[str]:
    """Строки перечня: без постоянных пар описи, с пометкой прежнего слоя."""
    return {p + (OLD if plugin.legacy(p.split(" → ", 1)[0]) else "") for p in pairs if p not in plugin.SHARED}


def shared_problems(pairs: set[str], listed: Iterable[str]) -> list[str]:
    """Постоянная пара описи не находится в дереве или стоит в перечне — описи верить нельзя."""
    rows = {ln.removesuffix(OLD) for ln in listed}
    return ([f"  постоянной пары нет в дереве — сними её из SHARED: {k}" for k in plugin.SHARED if k not in pairs]
            + [f"  постоянная пара стоит в перечне — сними строку: {k}" for k in plugin.SHARED if k in rows])


def _whole() -> dict[str, ast.Module]:
    return {**product_trees(), **suite_trees()}


@functools.lru_cache(maxsize=1)
def _found() -> frozenset[str]:
    """Пары настоящего дерева — один разбор на процесс прогона."""
    return frozenset(root_imports(_whole()))


def test_nothing_new_beyond_the_closed_list():
    grown, _ = closed_list_problems(listed_lines(_found()), LIST, CEILING)
    assert not grown, "вне среза резерва импортирован его корень:\n" + grown


def test_the_list_is_within_its_ceiling_and_holds_no_removed_imports():
    _, gone = closed_list_problems(listed_lines(_found()), LIST, CEILING)
    assert not gone, gone
    head = LIST.read_text(encoding="utf-8").splitlines()[:3]
    assert all(ln.startswith("#") for ln in head), "у перечня нет шапки о правиле"


def test_the_shared_table_is_closed_both_ways():
    problems = shared_problems(set(_found()), data_lines(LIST))
    assert not problems, "\n".join(problems)


def test_a_shared_pair_missing_from_the_tree_or_present_in_the_list_fails():
    (key,) = list(plugin.SHARED)[:1]
    assert shared_problems({key}, []) == []
    assert shared_problems(set(), []), "постоянная пара, которой в дереве нет, прошла"
    assert shared_problems({key}, [key]), "постоянная пара в перечне прошла"


_BASE = dict(awgbot__agent__gw__reserve____init__="", awgbot__agent__gw__reserve__api="", awgbot__core__guest="",
             awgbot__agent__wire__pair__words="", awgbot__render__reserve__gw="", awgbot__agent__peers__lanes="")


def test_the_guard_sees_every_way_of_importing_a_root():
    trees = planted(
        **_BASE,
        awgbot__agent__roles____init__="",
        awgbot__agent__peers__p1="import awgbot.agent.gw.reserve.x\n",
        awgbot__agent__peers__p2="from awgbot.agent.gw import reserve\n",
        awgbot__agent__peers__p3="from ..gw.reserve import api\n",
        awgbot__agent__peers__p4="def f():\n    import awgbot.agent.quorum.model\n",
        awgbot__agent__peers__p5="from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n"
                                 "    from awgbot.core.guest import Guest\n",
        awgbot__agent__peers__p6="import importlib\nimportlib.import_module('awgbot.agent.quorum.model')\n",
        awgbot__agent__peers__p7="from importlib import import_module\nimport_module('.zone', 'awgbot.core')\n",
        awgbot__agent__peers__p8="__import__('awgbot.core.guest')\n",
        awgbot__agent__peers__p9="from unittest import mock\nmock.patch('awgbot.render.reserve.gw.f')\n",
        awgbot__agent__peers__q1="import awgbot.agent\nx = awgbot.agent.gw.reserve.api.Api\n",
        awgbot__agent__peers__q2="from awgbot.agent.roles import gw_reserve\n",
        awgbot__agent__peers__q3="from awgbot.core.pair import api\n",
        tests5__x__test_s="def test_a(monkeypatch):\n    monkeypatch.setattr('awgbot.agent.wire.pair.words.X', 1)\n",
        tests5__x__test_t="import pytest\npytest.importorskip('awgbot.agent.gw.reserve')\n",
        tests5__net__x__test_a="from awgbot.agent.gw.reserve import api\n")
    assert sorted(root_imports(trees)) == [
        "awgbot/agent/peers/p1.py → awgbot.agent.gw.reserve.x",
        "awgbot/agent/peers/p2.py → awgbot.agent.gw.reserve",
        "awgbot/agent/peers/p3.py → awgbot.agent.gw.reserve.api",
        "awgbot/agent/peers/p4.py → awgbot.agent.quorum.model",
        "awgbot/agent/peers/p5.py → awgbot.core.guest",
        "awgbot/agent/peers/p6.py → awgbot.agent.quorum.model",
        "awgbot/agent/peers/p7.py → awgbot.core.zone",
        "awgbot/agent/peers/p8.py → awgbot.core.guest",
        "awgbot/agent/peers/p9.py → awgbot.render.reserve.gw",
        "awgbot/agent/peers/q1.py → awgbot.agent.gw.reserve.api",
        "awgbot/agent/peers/q2.py → awgbot.agent.roles.gw_reserve",
        "awgbot/agent/peers/q3.py → awgbot.core.pair.api",
        "tests5/net/x/test_a.py → awgbot.agent.gw.reserve.api",
        "tests5/x/test_s.py → awgbot.agent.wire.pair.words",
        "tests5/x/test_t.py → awgbot.agent.gw.reserve"]


def test_the_guard_leaves_alone_near_names_texts_and_the_slice_itself():
    trees = planted(
        **_BASE,
        awgbot__agent__peers__a='"""awgbot.agent.gw.reserve — только слово."""\n'
                                "from awgbot.agent.gw.reserved import x\n"
                                "print('awgbot.agent.gw.reserve')\n",
        awgbot__agent__gw__reserve__a="from awgbot.agent.quorum import rules\n",
        tests5__gw__reserve__test_a="from awgbot.agent.gw.reserve import api\n",
        tests5__core__guest__test_b="from awgbot.core.guest import Guest\n")
    assert root_imports(trees) == set()


def test_a_name_from_a_file_module_is_not_a_future_root():
    """`roles.py` — файл: `from awgbot.agent.roles import guest` берёт его функцию, а не корень."""
    trees = planted(awgbot__agent__roles="def guest(): ...\n",
                    awgbot__agent__peers__a="from awgbot.agent.roles import guest\n")
    assert root_imports(trees) == set()


def test_the_old_layer_mark_goes_by_path(monkeypatch):
    monkeypatch.setattr(plugin, "LEGACY", ("awgbot/domain/", "awgbot/agent/server.py"))
    trees = planted(**_BASE,
                    awgbot__domain__x="from awgbot.agent.gw.reserve import api\n",
                    awgbot__agent__server="from awgbot.agent.gw.reserve import api\n",
                    awgbot__agent__serverx="from awgbot.agent.gw.reserve import api\n")
    assert sorted(listed_lines(root_imports(trees))) == [
        "awgbot/agent/server.py → awgbot.agent.gw.reserve.api (прежний слой)",
        "awgbot/agent/serverx.py → awgbot.agent.gw.reserve.api",
        "awgbot/domain/x.py → awgbot.agent.gw.reserve.api (прежний слой)"]


def test_the_guard_is_not_green_by_emptiness():
    """Тот же разбор без пропуска среза видит на настоящем дереве импорты нескольких корней."""
    roots = {plugin.root_of(p.split(" → ", 1)[1]) for p in root_imports(_whole(), skip_slice=False)}
    assert len(roots) >= 3, f"разбор видит импорты корней: {sorted(r or '' for r in roots)}"
