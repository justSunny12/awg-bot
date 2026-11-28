"""Сторож «подпакет составного модуля берёт у соседнего подпакета только договор».

Внутри составных модулей агента `gw`, `slots`, `updates` подпакет берёт у
соседнего подпакета только его договор; иное — файл-не-договор («не договор») либо имя
`_имя` («закрытое»). Правило «от чужого модуля — только договор» действует между модулями
агента; внутри составного модуля подпакеты так же могли бы брать друг у друга внутренности.
Файлы прямо в пакете модуля (его собственная сборка) не считаются. Каталог модуля с именем роли файла модуля из
закрытого набора `ROLES` (`api`, `model`, `store`, `_host`, `needs`) — тот же файл, разложенный пакетом по порогу
длины, а не подпакет: его импорты и импорты из него не считаются, кроме закрытого файла внутри («закрытое»).

Договор подпакета:
- `api` и `model` (файл либо пакет);
- модуль с именем на `_model` и модуль `needs` — типы и протоколы;
- у подпакета, где договора `api` нет по устройству, — модули, названные в `OWN_CONTRACT`.

Односторонняя зависимость подпакетов (`ONE_WAY`): подпакет вправе брать у названного соседа его названные модули;
обратная стрелка — сосед берёт что угодно у того, кто берёт у него, — нарушение всегда, перечнем не прикрывается.
Запись `OWN_CONTRACT` или `ONE_WAY` на модуль либо подпакет, которых в дереве нет, — устаревшая.

Закрытый перечень «файл → полное.имя (не договор|закрытое)» — `nested_imports.txt` рядом;
он только убывает, потолок — `CEILING`.

Цена ошибки: подпакет, взявший закрытое у соседа, не даёт заменить ни один из них отдельно,
а правка внутренностей соседа молча ломает того, о ком его договор не знает.
"""
from __future__ import annotations

import ast
from pathlib import Path
from typing import Mapping

from tests5.kit.arch import ROOT, Place, _relative, closed_list_problems, package_of, planted, product_trees

AGENT = "awgbot/agent/"
NESTED = ("gw", "slots", "updates")
CONTRACT = frozenset({"api", "model", "needs"})
# роли файла модуля: такой каталог прямо в пакете модуля — его файл, разложенный пакетом, а не подпакет
ROLES = frozenset({"api", "model", "store", "_host", "needs"})
# подпакет без договора `api` по устройству → модули, которые соседям отданы договором
OWN_CONTRACT: dict[tuple[str, str], frozenset[str]] = {
    # общая библиотека разбора выпусков модуля — договора `api` нет по устройству
    ("updates", "github"): frozenset({"release", "pick", "listing"}),
}
# (модуль, кто берёт, у кого) → модули соседа, которые брать вправе; обратная стрелка — нарушение всегда
ONE_WAY: dict[tuple[str, str, str], frozenset[str]] = {
    # шаг своего сервера в наборе — та же установка, что и одиночное обновление сервера (применение, срок
    # наблюдения, откат, цель): набор её зовёт, а не повторяет; своя установка о наборе не знает и меняется без него
    ("updates", "_fleet", "_self"): frozenset({"apply", "target"}),
}
BACK = "(обратная стрелка)"
LIST = ROOT / "tests5" / "arch" / "nested_imports.txt"
CEILING = 0                                             # строк перечня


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
        if not (rel.startswith(AGENT) and len(bits) >= 5 and bits[2] in modules) or bits[3] in ROLES:
            continue                                         # пакет роли судится, как файл модуля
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
                if (bits[2], full[3], bits[3]) in ONE_WAY:
                    out.append(Place(rel, node.lineno, f"{'.'.join(full)} {BACK}"))
                    continue
                if not closed and path and path[0] in ONE_WAY.get((bits[2], bits[3], full[3]), frozenset()):
                    continue                                 # односторонняя зависимость по записи
                if full[3] in ROLES and not closed:
                    continue                                 # файл модуля, разложенный пакетом
                if closed or not path or not _contract(bits[2], full[3], path[-1]):
                    out.append(Place(rel, node.lineno, f"{'.'.join(full)} ({'закрытое' if closed else 'не договор'})"))
    return out


def nested_lines(places: list[Place]) -> set[str]:
    return {f"{p.file} → {p.what}" for p in places}


def stale_entries(trees: Mapping[str, ast.Module]) -> list[str]:
    """Записи `OWN_CONTRACT` и `ONE_WAY` на модуль или подпакет, которых в дереве нет."""
    folders = {r.rpartition("/")[0] for r in trees}
    out = [f"{AGENT}{m}/{who}" for m, who, _ in ONE_WAY if f"{AGENT}{m}/{who}" not in folders]
    named = [*(((m, sub), names) for (m, sub), names in OWN_CONTRACT.items()),
             *(((m, sub), names) for (m, _, sub), names in ONE_WAY.items())]
    for (m, sub), names in named:
        out += [f"awgbot.agent.{m}.{sub}.{n}" for n in sorted(names)
                if _file_of(trees, f"awgbot.agent.{m}.{sub}.{n}") is None]
    return sorted(set(out))


def guard_problems(lines: set[str], listed: Path, ceiling: int) -> tuple[str, str]:
    """(что выросло, что можно снять): перечень и потолок, плюс обратные стрелки — даже внесённые в перечень."""
    grown, gone = closed_list_problems(lines, listed, ceiling)
    back = "\n".join(f"  обратная стрелка: {ln}" for ln in sorted(lines) if ln.endswith(BACK))
    return "\n".join(x for x in (grown, back) if x), gone


def test_nothing_new_beyond_the_closed_list():
    grown, _ = guard_problems(nested_lines(nested_imports(product_trees())), LIST, CEILING)
    assert not grown, "подпакет составного модуля берёт у соседнего не договор:\n" + grown


def test_the_list_is_within_its_ceiling_and_holds_no_removed_imports():
    _, gone = guard_problems(nested_lines(nested_imports(product_trees())), LIST, CEILING)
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


def test_a_role_package_is_the_module_file_in_both_directions():
    """Пакет роли модуля — его файл, разложенный пакетом: импорт из него подпакетом и им из подпакета не считается;
    закрытый файл пакета роли — «закрытое»."""
    trees = planted(
        awgbot__agent__slots__api="", awgbot__agent__slots__model____init__="", awgbot__agent__slots__model___base="",
        awgbot__agent__slots__store____init__="", awgbot__agent__slots__store__state="",
        awgbot__agent__slots___host____init__="", awgbot__agent__slots__needs____init__="",
        awgbot__agent__slots__feeds__held="", awgbot__agent__slots__feeds___x="",
        awgbot__agent__slots__snap__a="from awgbot.agent.slots.model import Row, Kind\n"
                                      "from awgbot.agent.slots import model, store, needs\n"
                                      "from awgbot.agent.slots.store import SlotRow\n"
                                      "from awgbot.agent.slots.store.state import SlotKey\n"
                                      "from awgbot.agent.slots._host import ran_refused\n"
                                      "from awgbot.agent.slots.needs import Traffic\n"
                                      "from ..model import Kind\n"
                                      "from awgbot.agent.slots.model._base import Base\n"      # закрытое
                                      "from awgbot.agent.slots.model import _base\n",          # закрытое
        awgbot__agent__slots__model__kinds="from awgbot.agent.slots.feeds.held import Held\n"
                                           "from awgbot.agent.slots.feeds._x import y\n",
        awgbot__agent__slots__store__rows="from awgbot.agent.slots.feeds import held\n",
        awgbot__agent__slots___host__run="from awgbot.agent.slots.feeds._x import y\n")
    assert sorted(nested_lines(nested_imports(trees))) == [
        "awgbot/agent/slots/snap/a.py → awgbot.agent.slots.model._base (закрытое)",
        "awgbot/agent/slots/snap/a.py → awgbot.agent.slots.model._base.Base (закрытое)"]


def test_a_role_package_is_a_closed_set_of_names():
    """Каталог модуля с именем вне набора ролей — подпакет, как был: его импорты и импорты из него судятся."""
    trees = planted(
        awgbot__agent__slots__api="", awgbot__agent__slots__feeds__held="", awgbot__agent__slots__jobs__tick="",
        awgbot__agent__slots__models__kinds="", awgbot__agent__slots__snap__a=(
            "from awgbot.agent.slots.feeds.held import Held\n"
            "from awgbot.agent.slots.jobs.tick import Tick\n"
            "from awgbot.agent.slots.models.kinds import Kind\n"),
        awgbot__agent__slots__jobs__tock="from awgbot.agent.slots.feeds.held import Held\n")
    assert sorted(nested_lines(nested_imports(trees))) == [
        "awgbot/agent/slots/jobs/tock.py → awgbot.agent.slots.feeds.held.Held (не договор)",
        "awgbot/agent/slots/snap/a.py → awgbot.agent.slots.feeds.held.Held (не договор)",
        "awgbot/agent/slots/snap/a.py → awgbot.agent.slots.jobs.tick.Tick (не договор)",
        "awgbot/agent/slots/snap/a.py → awgbot.agent.slots.models.kinds.Kind (не договор)"]
    assert "store" in ROLES and "jobs" not in ROLES and "models" not in ROLES


def test_an_own_contract_is_its_named_modules_only(monkeypatch):
    """Договор подпакета без `api` — только названные модули и только у него: тот же файл у другого
    подпакета договором не становится."""
    monkeypatch.setitem(OWN_CONTRACT, ("gw", "fsm"), frozenset({"table", "engine", "views"}))
    trees = planted(
        awgbot__agent__gw__api="", awgbot__agent__gw__fsm____init__="",
        awgbot__agent__gw__fsm__table="", awgbot__agent__gw__fsm__engine="",
        awgbot__agent__gw__fsm__views="", awgbot__agent__gw__fsm__store="",
        awgbot__agent__gw__fsm__codec="", awgbot__agent__gw__lane__table="",
        awgbot__agent__gw__probe__a="from awgbot.agent.gw.fsm.table import Table, _hidden\n"
                                     "from awgbot.agent.gw.fsm import engine, views\n"
                                     "from awgbot.agent.gw.fsm.views import View\n"
                                     "from awgbot.agent.gw.fsm.store import Store\n"
                                     "from awgbot.agent.gw.fsm import codec\n"
                                     "from awgbot.agent.gw.lane.table import Rows\n")
    assert sorted(nested_lines(nested_imports(trees))) == [
        "awgbot/agent/gw/probe/a.py → awgbot.agent.gw.fsm.codec (не договор)",
        "awgbot/agent/gw/probe/a.py → awgbot.agent.gw.fsm.store.Store (не договор)",
        "awgbot/agent/gw/probe/a.py → awgbot.agent.gw.fsm.table._hidden (закрытое)",
        "awgbot/agent/gw/probe/a.py → awgbot.agent.gw.lane.table.Rows (не договор)"]


def test_the_guard_judges_every_compound_module():
    """Сторож не зелёный по пустоте: в каждом составном модуле есть подпакеты, чьи импорты он судит."""
    trees = product_trees()
    for module in NESTED:
        subs = {r.split("/")[3] for r in trees if r.startswith(f"{AGENT}{module}/") and len(r.split("/")) >= 5
                and r.split("/")[3] not in ROLES}
        assert len(subs) >= 2, f"в модуле {module} меньше двух подпакетов — сторожу нечего проверять"


def test_no_entry_names_a_missing_module():
    stale = stale_entries(product_trees())
    assert not stale, "устаревшие записи договора подпакетов:\n" + "\n".join(stale)


def test_a_one_way_entry_lets_its_modules_through_and_never_the_back_arrow(monkeypatch):
    """Запись `ONE_WAY` пропускает только названные модули соседа и только тому, кто назван; любой импорт в обратную
    сторону — обратная стрелка, даже договора."""
    monkeypatch.setitem(ONE_WAY, ("gw", "fleet", "own"), frozenset({"apply", "target"}))
    trees = planted(
        awgbot__agent__gw__api="", awgbot__agent__gw__fleet__common="", awgbot__agent__gw__fleet__api="",
        awgbot__agent__gw__own__apply="", awgbot__agent__gw__own__target="", awgbot__agent__gw__own__other="",
        awgbot__agent__gw__fleet__a="from awgbot.agent.gw.own.apply import guard, rolled\n"
                                    "from awgbot.agent.gw.own import apply, target\n"
                                    "from ..own.target import ceiling\n"
                                    "from awgbot.agent.gw.own.apply import _hidden\n"               # закрытое
                                    "from awgbot.agent.gw.own.other import x\n"                     # вне записи
                                    "from awgbot.agent.gw import own\n",                            # пакет целиком
        awgbot__agent__gw__own__b="from awgbot.agent.gw.fleet.common import Rec\n"                 # обратная
                                  "from awgbot.agent.gw.fleet import api\n",                        # обратная, договор
        awgbot__agent__gw__lane__c="from awgbot.agent.gw.own.apply import guard\n")                 # не тот, кто назван
    assert sorted(nested_lines(nested_imports(trees))) == [
        "awgbot/agent/gw/fleet/a.py → awgbot.agent.gw.own (не договор)",
        "awgbot/agent/gw/fleet/a.py → awgbot.agent.gw.own.apply._hidden (закрытое)",
        "awgbot/agent/gw/fleet/a.py → awgbot.agent.gw.own.other.x (не договор)",
        "awgbot/agent/gw/lane/c.py → awgbot.agent.gw.own.apply.guard (не договор)",
        f"awgbot/agent/gw/own/b.py → awgbot.agent.gw.fleet.api {BACK}",
        f"awgbot/agent/gw/own/b.py → awgbot.agent.gw.fleet.common.Rec {BACK}"]


def test_a_back_arrow_is_red_even_when_listed(tmp_path, monkeypatch):
    listed = tmp_path / "list.txt"
    line = f"awgbot/agent/gw/own/b.py → awgbot.agent.gw.fleet.common.Rec {BACK}"
    listed.write_text(f"# шапка\n{line}\n", encoding="utf-8")
    monkeypatch.setattr("tests5.kit.arch.ROOT", tmp_path)
    assert closed_list_problems({line}, listed, 1) == ("", ""), "перечень сам по себе строку пропускает"
    grown, gone = guard_problems({line}, listed, 1)
    assert line in grown and not gone, "внесённая в перечень обратная стрелка прошла"


def test_an_entry_on_a_missing_module_is_stale(monkeypatch):
    monkeypatch.setitem(OWN_CONTRACT, ("gw", "lib"), frozenset({"release", "gone"}))
    monkeypatch.setitem(ONE_WAY, ("gw", "fleet", "own"), frozenset({"apply", "lost"}))
    monkeypatch.setitem(ONE_WAY, ("gw", "nobody", "own"), frozenset({"apply"}))
    trees = planted(awgbot__agent__gw__lib__release="", awgbot__agent__gw__fleet__a="",
                    awgbot__agent__gw__own__apply="")
    assert [e for e in stale_entries(trees) if ".gw." in e or "/gw/" in e] == [
        "awgbot.agent.gw.lib.gone", "awgbot.agent.gw.own.lost", "awgbot/agent/gw/nobody"]
