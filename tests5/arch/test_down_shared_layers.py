"""Сторожа-потолки: общие слои не становятся вторым домом правил областей.

У общего слоя нет правила чужого модуля: ядро агента вправе импортировать любой модуль агента,
`common` — любая часть, а чтение, названное в `reads` реестра владения, законно по определению.
Поэтому всё, что туда положено «чтобы было доступно», выходит из-под договоров владельцев.

- Файлы ядра агента. Закрытый перечень файлов `awgbot/agent/kernel/**` —
  `down_kernel_files.txt` рядом; предметные файлы (ключи AWG) помечены в нём пояснением и
  считаются отдельно.
  Шаги схемы `kernel/steps/sNNN` растут по своему правилу и в перечень не входят; всё иное
  под `steps/` — входит.
- `common` для одной части. Модуль `awgbot/common/**`, который берёт меньше двух частей из
  `proto`, `core`, `agent`, `render`, общим не является — это код одной части, лежащий
  там, где его вправе взять любая. Берёт — значит импортирует сам (на любом уровне, строкой
  в `import_module`, цепочкой от пакета) или через другой модуль `common`. Закрытый перечень
  «файл: кто берёт» —
  `down_common_one_part.txt` рядом.
- Разрешённые чтения чужого. Пары «ресурс ← читатель» из `reads` реестра
  `awgbot/proto/owners.toml` — закрытый перечень `down_reads.txt` рядом:
  каждая пара — место, где правка владельца требует правки читателя.

Цена ошибки: общее правило правят в `common` и ломают часть, о которой не думали; ключи
канала меняют «в ядре» — и падает сопряжение шлюза; новая строка `reads`
узаконивает чтение чужой таблицы, и смена колонки у владельца ломает экран соседа. Перечни
только убывают.
"""
from __future__ import annotations

import ast
import re
from typing import Mapping


from awgbot.proto import owners
from tests5.kit.arch import (ROOT, closed_list_problems, data_lines, planted, product_trees, tree_imports)


KERNEL = "awgbot/agent/kernel/"
COMMON = "awgbot/common/"
PARTS = frozenset({"proto", "core", "agent", "render"})
NOTE = "  # "
KERNEL_LIST = ROOT / "tests5" / "arch" / "down_kernel_files.txt"
COMMON_LIST = ROOT / "tests5" / "arch" / "down_common_one_part.txt"
READS_LIST = ROOT / "tests5" / "arch" / "down_reads.txt"

KERNEL_CEILING = 36                                     # файлов ядра вне шагов схемы — новых не появляется
# (scheddue.py: сроки запусков вне расписания и перевод часов хоста вынесены из schedrun.py, чтобы тот не перерос
# 500 строк)
# (35-й и 36-й — events/digest.py и events/adopt.py: сводка после простоя вынесена из events/queue.py, чтобы он не
# перерос 500 строк с приёмом события шлюза; приём — правило годности записи источнику и ключи в пространстве
# источника — своим файлом очереди)
# (34-й — schedtimer.py: `Timer` модулям вынесен из schedrun.py, чтобы тот не перерос 500 строк, когда `Timer`
# стал отдавать период такта `monitor` — владелец периода планировщик, модули его настройку не читают)
# (33-й — events/debts.py: долги действий очереди — исполнение действия по исходу и отступ повторов — вынесены,
# чтобы events/queue.py не перерос 500 строк)
# (31-й и 32-й — schedlog.py и schedtask.py: планировщик ядра поделён по смыслу — договор тактов, исполнение,
# долгие задачи, строки журнала; прежде договор и исполнение импортировали друг друга по кругу)
# (30-й — events/letters.py: письма очереди вынесены, чтобы events/queue.py не перерос 500 строк)
# (29-й — `merging.py`: шов слияния копии у владельцев — форма шага и правила ключей состояния по реестру, ядро о
# плане восстановления не знает)
SUBJECT_CEILING = 1                                     # из них предметных (строки с пояснением) — только вниз
COMMON_CEILING = 7                                     # модулей common, взятых меньше чем двумя частями
READS_CEILING = 38                                      # пар «ресурс ← читатель» — только вниз
# 39-я — автозагрузка юнита службы хоста: включает его установщик, а во время работы его процесса нет
# (−1 nftables.service ← core.fw, +1 awg-bot-guard.service ← core.fw: службу nftables служба хоста больше не
# включает, а юнит загрузки своей таблицы поднимает, когда впервые положила файл — обоснование в down_reads.txt)
# (+1 — dnsmasq.service ← core.route: обвязка транзита зовёт скрипт резолвера, который читает и сносит службу)
# (+1 — dnsmasq.service ← core.dns: системную службу на адресе резолвера пользователей выключает скрипт резолвера)
# (+2 — core/core.env: файл окружения службы хоста пишет установщик, читатели — в down_reads.txt)
# (+1 — jobs.lock: замок заданий установщик пробует без сокета, обоснование — в down_reads.txt)

_STEP = re.compile(r"s\d{3}(\.py)?$")


# ── ядро агента ─────────────────────────────────────────────────────────────

def kernel_files(trees: Mapping[str, ast.Module]) -> set[str]:
    """Файлы ядра агента, кроме шагов схемы (`steps/__init__.py`, `steps/sNNN.py`, `steps/sNNN/**`)."""
    out = set()
    for rel in trees:
        if not rel.startswith(KERNEL):
            continue
        bits = rel[len(KERNEL):].split("/")
        if bits[0] == "steps" and (bits[1:] == ["__init__.py"] or _STEP.match(bits[1])):
            continue
        out.add(rel)
    return out


def split_notes(lines: list[str]) -> tuple[list[str], list[str]]:
    """(все строки без пояснений, строки с пояснением) перечня с хвостами «  # почему»."""
    return [ln.split(NOTE)[0] for ln in lines], [ln.split(NOTE)[0] for ln in lines if NOTE in ln]


def kernel_problems(found: set[str], listed: list[str]) -> tuple[list[str], list[str]]:
    """(новые файлы ядра, строки перечня без файла)."""
    names, _subject = split_notes(listed)
    return sorted(found - set(names)), sorted(set(names) - found)


# ── common ──────────────────────────────────────────────────────────────────

def _common_file(trees: Mapping[str, ast.Module], target: str) -> str | None:
    """Файл `awgbot/common/**`, который отдаёт импорт `target` (самый длинный модуль в пути)."""
    bits = target.split(".")
    while len(bits) > 2:
        base = "/".join(bits)
        for cand in (f"{base}.py", f"{base}/__init__.py"):
            if cand in trees:
                return cand if cand.startswith(COMMON) else None
        bits.pop()
    return None


def _chains(rel: str, tree: ast.Module) -> list[str]:
    """Пути цепочек атрибутов от имён, связанных импортом с пакетом (`from awgbot import common`,
    `import awgbot`, `from awgbot.common import srvaddr`): сам импорт называет только пакет."""
    pkg = rel.split("/")[:-1]
    bound: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                bound[a.asname or a.name.split(".")[0]] = a.name if a.asname else a.name.split(".")[0]
        elif isinstance(node, ast.ImportFrom):
            base = pkg[:len(pkg) - (node.level - 1)] if node.level > 1 else pkg if node.level else []
            head = ".".join([*base, *([node.module] if node.module else [])])
            for a in node.names:
                bound[a.asname or a.name] = f"{head}.{a.name}"
    inner = {id(n.value) for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
    out = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Attribute) or id(node) in inner:
            continue
        attrs: list[str] = []
        cur: ast.expr = node
        while isinstance(cur, ast.Attribute):
            attrs.insert(0, cur.attr)
            cur = cur.value
        if isinstance(cur, ast.Name) and cur.id in bound:
            out.append(".".join([bound[cur.id], *attrs]))
    return out


def _bare_package(rel: str, tree: ast.Module) -> bool:
    """`__init__.py` без кода (пусто или одна докстрока): пакет — не модуль с правилами."""
    return rel.endswith("/__init__.py") and all(
        isinstance(st, ast.Expr) and isinstance(st.value, ast.Constant) for st in tree.body)


def common_users(trees: Mapping[str, ast.Module]) -> dict[str, set[str]]:
    """Файл `awgbot/common/**` → части, которые его берут: сами или через другой модуль `common`.
    Пакеты без кода в `__init__.py` не считаются."""
    users: dict[str, set[str]] = {rel: set() for rel, tree in trees.items()
                                  if rel.startswith(COMMON) and not _bare_package(rel, tree)}
    inside: dict[str, set[str]] = {rel: set() for rel in users}       # файл common → кого из common он берёт
    for rel, tree in trees.items():
        bits = rel.split("/")
        part = bits[1] if len(bits) > 2 else ""
        if part not in PARTS and part != "common":
            continue
        targets = [imp.target for imp in tree_imports(rel, tree, trees)] + _chains(rel, tree)
        for target in targets:
            taken = _common_file(trees, target) if target.startswith("awgbot.common") else None
            if taken is None or taken not in users or taken == rel:
                continue
            if part == "common":
                inside.setdefault(rel, set()).add(taken)
            else:
                users[taken].add(part)
    changed = True
    while changed:                                        # что берёт модуль common, то берут и его части
        changed = False
        for rel, takes in inside.items():
            for taken in takes:
                more = users.get(rel, set()) - users[taken]
                if more:
                    users[taken] |= more
                    changed = True
    return users


def one_part_lines(users: Mapping[str, set[str]]) -> set[str]:
    return {f"{rel}: {', '.join(sorted(parts)) or 'никто'}" for rel, parts in users.items() if len(parts) < 2}


# ── reads ───────────────────────────────────────────────────────────────────

def read_pairs(reg: owners.Registry) -> set[str]:
    return {f"{r.kind} {r.name} ← {reader}" for r in reg.records for reader in r.reads}


# ── потолки ─────────────────────────────────────────────────────────────────

def test_the_files_of_the_agent_kernel_are_a_closed_list():
    listed = data_lines(KERNEL_LIST)
    new, gone = kernel_problems(kernel_files(product_trees()), listed)
    assert not new, ("в ядре агента новый файл — ядро держит соединение, шов состояния, такты и очередь событий; "
                     "предметное живёт в модуле-владельце под его договором:\n  " + "\n  ".join(new))
    assert not gone, "файла ядра больше нет — сними строку из перечня и опусти потолок:\n  " + "\n  ".join(gone)
    names, subject = split_notes(listed)
    assert len(names) == len(set(names)), "в перечне файлов ядра повтор"
    assert len(names) <= KERNEL_CEILING, f"перечень файлов ядра — {len(names)} строк при потолке {KERNEL_CEILING}"
    assert len(names) == KERNEL_CEILING, f"файлов ядра стало меньше — опусти потолок до {len(names)}"
    assert len(subject) <= SUBJECT_CEILING, (f"предметных файлов ядра — {len(subject)} при потолке "
                                             f"{SUBJECT_CEILING}: помета только снимается вместе с файлом")
    assert len(subject) == SUBJECT_CEILING, f"предметных файлов ядра стало меньше — опусти потолок до {len(subject)}"


def test_common_modules_taken_by_fewer_than_two_parts_are_a_closed_list():
    grown, gone = closed_list_problems(one_part_lines(common_users(product_trees())), COMMON_LIST, COMMON_CEILING)
    assert not grown, ("модуль common берёт меньше двух частей — это код одной части: его место в ней, "
                       "под её договором («файл: кто берёт»):\n" + grown)
    assert not gone, gone


def test_allowed_reads_of_a_foreign_resource_are_a_closed_list():
    grown, gone = closed_list_problems(read_pairs(owners.load()), READS_LIST, READS_CEILING)
    assert not grown, ("в реестре владения новое разрешённое чтение чужого ресурса — спроси владельца операцией "
                       "его договора («вид имя ← читатель»):\n" + grown)
    assert not gone, gone


# ── сторож видит подложенное ────────────────────────────────────────────────

def test_the_guard_sees_a_planted_file_in_the_kernel():
    trees = planted(awgbot__agent__kernel__db="", awgbot__agent__kernel__pairkeys="",
                    awgbot__agent__kernel__events__queue="", awgbot__agent__kernel__events__words="",
                    awgbot__agent__kernel__steps____init__="", awgbot__agent__kernel__steps__s003="",
                    awgbot__agent__kernel__steps__s004__rows="", awgbot__agent__kernel__steps__helpers="",
                    awgbot__agent__kernel__steps__s004x="", awgbot__agent__x__ops="")
    found = kernel_files(trees)
    assert found == {"awgbot/agent/kernel/db.py", "awgbot/agent/kernel/pairkeys.py",
                     "awgbot/agent/kernel/events/queue.py", "awgbot/agent/kernel/events/words.py",
                     "awgbot/agent/kernel/steps/helpers.py", "awgbot/agent/kernel/steps/s004x.py"}
    listed = ["awgbot/agent/kernel/db.py", "awgbot/agent/kernel/events/queue.py",
              "awgbot/agent/kernel/transit.py  # предметное: переходные типы"]
    new, gone = kernel_problems(found, listed)
    assert new == ["awgbot/agent/kernel/events/words.py", "awgbot/agent/kernel/pairkeys.py",
                   "awgbot/agent/kernel/steps/helpers.py", "awgbot/agent/kernel/steps/s004x.py"]
    assert gone == ["awgbot/agent/kernel/transit.py"]
    assert split_notes(listed)[1] == ["awgbot/agent/kernel/transit.py"]


def test_the_guard_counts_who_takes_a_common_module_through_every_form_of_import():
    trees = planted(
        awgbot__common____init__="", awgbot__common__shared="", awgbot__common__lonely="",
        awgbot__common__unused="", awgbot__common__lazy="", awgbot__common__chained="",
        awgbot__common__pack____init__="from . import inner\n", awgbot__common__pack__inner="",
        awgbot__common__pack__side="",
        awgbot__agent__x__ops="from awgbot.common import shared, lonely, pack\n"
                              "def f():\n    from awgbot.common.lazy import go\n    return go\n",
        awgbot__render__a="import importlib\nfrom awgbot.common import shared\nfrom awgbot import common\n"
                       "def f():\n    return importlib.import_module('awgbot.common.lazy')\n"
                       "def g():\n    return common.chained.value, common.pack.side.value\n",
        awgbot__core__b="import awgbot.common.chained as c\nfrom awgbot.common.pack import inner\n")
    users = common_users(trees)
    assert users["awgbot/common/shared.py"] == {"agent", "render"}
    assert users["awgbot/common/lazy.py"] == {"agent", "render"}, "ленивый импорт и импорт строкой — тоже берёт"
    assert users["awgbot/common/chained.py"] == {"core", "render"}, "цепочка от пакета — тоже берёт"
    assert users["awgbot/common/pack/inner.py"] == {"agent", "core"}, "взявший пакет берёт и то, что берёт пакет"
    assert sorted(one_part_lines(users)) == [
        "awgbot/common/lonely.py: agent",
        "awgbot/common/pack/__init__.py: agent",
        "awgbot/common/pack/side.py: render",
        "awgbot/common/unused.py: никто"]


def test_the_guard_sees_a_planted_read_of_a_foreign_resource():
    rec = 'backup = "in"\n'
    reg = owners.parse(f'[db.x_rows]\nowner = "agent.x"\nreads = ["agent.y", "core.files"]\n{rec}\n'
                       f'[db.y_rows]\nowner = "agent.y"\nreads = ["agent.z"]\n{rec}\n'
                       f'[db.z_rows]\nowner = "agent.z"\n{rec}')
    assert read_pairs(reg) == {"db x_rows ← agent.y", "db x_rows ← core.files", "db y_rows ← agent.z"}


def test_the_walk_sees_the_kernel_the_common_modules_and_the_reads():
    """Сторож не зелёный по пустоте: файлов ядра и модулей common — десятки, чтений реестра — десятки."""
    trees = product_trees()
    assert len(kernel_files(trees)) >= 20
    users = common_users(trees)
    assert len(users) >= 12 and sum(len(p) >= 2 for p in users.values()) >= 5
    assert len(read_pairs(owners.load())) >= 20
