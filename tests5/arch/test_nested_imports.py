"""Сторож «подпакет составного модуля берёт у соседнего подпакета только договор».

Внутри составных модулей агента `reserve`, `gw`, `slots`, `updates` подпакет берёт у
соседнего подпакета только его договор; иное — файл-не-договор («не договор») либо имя
`_имя` («закрытое»). Правило «от чужого модуля — только договор» действует между модулями
агента; внутри составного модуля подпакеты так же могли бы брать друг у друга внутренности.
Файлы прямо в пакете модуля (его собственная сборка) не считаются.

Договор подпакета:
- `api` и `model` (файл либо пакет);
- модуль с именем на `_model` и модуль `needs` — типы и протоколы;
- у `reserve/fsm`, где договора `api` нет по устройству, — `table`, `engine`, `views`.

Закрытый перечень «файл → полное.имя (не договор|закрытое)» — `nested_imports.txt` рядом;
он только убывает, потолок — `CEILING`.

Цена ошибки: подпакет, взявший закрытое у соседа, не даёт заменить ни один из них отдельно,
а правка внутренностей соседа молча ломает того, о ком его договор не знает.
"""
from __future__ import annotations

import ast
from typing import Mapping

from tests5.kit.arch import ROOT, Place, _relative, closed_list_problems, package_of, planted, product_trees

AGENT = "awgbot/agent/"
NESTED = ("reserve", "gw", "slots", "updates")
CONTRACT = frozenset({"api", "model", "needs"})
# подпакет без договора `api` по устройству → модули, которые соседям отданы договором
OWN_CONTRACT: dict[tuple[str, str], frozenset[str]] = {("reserve", "fsm"): frozenset({"table", "engine", "views"})}
LIST = ROOT / "tests5" / "arch" / "nested_imports.txt"
CEILING = 281                                           # строк перечня


def _private(name: str) -> bool:
    return name.startswith("_") and not name.startswith("__")


def _file_of(trees: Mapping[str, ast.Module], module: str) -> str | None:
    base = module.replace(".", "/")
    return next((c for c in (f"{base}.py", f"{base}/__init__.py") if c in trees), None)


def _contract(module: str, sub: str, name: str) -> bool:
    return name in CONTRACT or name.endswith("_model") or name in OWN_CONTRACT.get((module, sub), frozenset())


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
                if closed or not path or not _contract(bits[2], full[3], path[-1]):
                    out.append(Place(rel, node.lineno, f"{'.'.join(full)} ({'закрытое' if closed else 'не договор'})"))
    return out


def nested_lines(places: list[Place]) -> set[str]:
    return {f"{p.file} → {p.what}" for p in places}


def test_nothing_new_beyond_the_closed_list():
    grown, _ = closed_list_problems(nested_lines(nested_imports(product_trees())), LIST, CEILING)
    assert not grown, "подпакет составного модуля берёт у соседнего не договор:\n" + grown


def test_the_list_is_within_its_ceiling_and_holds_no_removed_imports():
    _, gone = closed_list_problems(nested_lines(nested_imports(product_trees())), LIST, CEILING)
    assert not gone, gone
    head = LIST.read_text(encoding="utf-8").splitlines()[:3]
    assert all(ln.startswith("#") for ln in head), "у перечня нет шапки о правиле"


def test_the_list_check_catches_newcomers_stale_lines_and_a_loose_ceiling(tmp_path, monkeypatch):
    listed = tmp_path / "list.txt"
    listed.write_text("# шапка\na → x (не договор)\nb → y (закрытое)\n", encoding="utf-8")
    monkeypatch.setattr("tests5.kit.arch.ROOT", tmp_path)
    assert closed_list_problems({"a → x (не договор)", "b → y (закрытое)"}, listed, 2) == ("", "")
    grown, _ = closed_list_problems({"a → x (не договор)", "b → y (закрытое)", "c → z (не договор)"}, listed, 2)
    assert "c → z" in grown, "новая строка не названа"
    _, gone = closed_list_problems({"a → x (не договор)"}, listed, 2)
    assert "b → y" in gone, "строка, которой в дереве нет, не названа"
    grown, gone = closed_list_problems({"a → x (не договор)", "b → y (закрытое)"}, listed, 1)
    assert grown and not gone, "перечень длиннее потолка прошёл"
    _, gone = closed_list_problems({"a → x (не договор)", "b → y (закрытое)"}, listed, 3)
    assert gone, "потолок выше перечня прошёл"


def test_the_guard_sees_planted_imports_between_subpackages():
    trees = planted(
        awgbot__agent__gw__api="", awgbot__agent__gw__ops="", awgbot__agent__gw__host__api="",
        awgbot__agent__gw__host__model="", awgbot__agent__gw__host__keys="", awgbot__agent__gw__host___ports="",
        awgbot__agent__gw__host__sub__model="", awgbot__agent__gw__host__needs="",
        awgbot__agent__gw__host__cand_model="", awgbot__agent__gw__lan___own="", awgbot__agent__slots__x__a="",
        awgbot__agent__devices__ops="",
        awgbot__agent__gw__lan__a="from awgbot.agent.gw.host.keys import log\n"                       # не договор
                                  "from awgbot.agent.gw.host import keys, model\n"                    # keys — не договор
                                  "from awgbot.agent.gw.host._ports import Check\n"                   # закрытое
                                  "from awgbot.agent.gw.host.model import _Row, Row\n"                # _Row — закрытое
                                  "from ..host import _ports\n"                                       # закрытое
                                  "from awgbot.agent.gw import host\n"                               # пакет соседа целиком
                                  "from awgbot.agent.gw.host.api import Api\n"
                                  "from awgbot.agent.gw.host.sub.model import Kind\n"
                                  "from awgbot.agent.gw.host.needs import Port\n"
                                  "from awgbot.agent.gw.host.cand_model import Cand\n"
                                  "from awgbot.agent.gw.host import cand_model\n"
                                  "from awgbot.agent.gw.lan._own import mine\n"                       # свой подпакет
                                  "from . import _own\n"                                              # свой подпакет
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


def test_the_fsm_contract_is_its_table_engine_and_views_only():
    """Договор `reserve/fsm` — только три названных модуля и только у него: тот же файл у другого
    подпакета договором не становится."""
    trees = planted(
        awgbot__agent__reserve__api="", awgbot__agent__reserve__fsm____init__="",
        awgbot__agent__reserve__fsm__table="", awgbot__agent__reserve__fsm__engine="",
        awgbot__agent__reserve__fsm__views="", awgbot__agent__reserve__fsm__store="",
        awgbot__agent__reserve__fsm__codec="", awgbot__agent__reserve__pair__table="",
        awgbot__agent__reserve__quorum__a="from awgbot.agent.reserve.fsm.table import Table, _hidden\n"
                                          "from awgbot.agent.reserve.fsm import engine, views\n"
                                          "from awgbot.agent.reserve.fsm.views import View\n"
                                          "from awgbot.agent.reserve.fsm.store import Store\n"
                                          "from awgbot.agent.reserve.fsm import codec\n"
                                          "from awgbot.agent.reserve.pair.table import Rows\n")
    assert sorted(nested_lines(nested_imports(trees))) == [
        "awgbot/agent/reserve/quorum/a.py → awgbot.agent.reserve.fsm.codec (не договор)",
        "awgbot/agent/reserve/quorum/a.py → awgbot.agent.reserve.fsm.store.Store (не договор)",
        "awgbot/agent/reserve/quorum/a.py → awgbot.agent.reserve.fsm.table._hidden (закрытое)",
        "awgbot/agent/reserve/quorum/a.py → awgbot.agent.reserve.pair.table.Rows (не договор)"]


def test_the_guard_judges_every_compound_module():
    """Сторож не зелёный по пустоте: в каждом составном модуле есть подпакеты, чьи импорты он судит."""
    trees = product_trees()
    for module in NESTED:
        subs = {r.split("/")[3] for r in trees if r.startswith(f"{AGENT}{module}/") and len(r.split("/")) >= 5}
        assert len(subs) >= 2, f"в модуле {module} меньше двух подпакетов — сторожу нечего проверять"
