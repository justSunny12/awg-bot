"""Вид «счётчики» называют только писатели закрытого перечня; отметки вида «после записей» у ядра нет.

Вид называет слово `counters` в вызове `tx(...)`: постоянное `None` / `False` счётчиком ничего не объявляет, любое
иное значение (`True`, переменная, выражение, раскрытие `**слов`) — может. Перечень сверяется на равенство: файл
вне перечня с таким вызовом — красный, и строка перечня, за которой вызова уже нет, — тоже. Ловится вызов по имени
`tx`; синоним (`f = k.tx`), `partial`, `getattr` и закрытый `_tx` сторож не видит — такой обход нарочный, его ловит
ревью.

Цена ошибки: рамка счётчиков вокруг записи, которую ждут такты соседей, глушит их побудку; отметка «после записей»
объявляла бы счётчиками и чужую запись той же транзакции.
"""
from __future__ import annotations

import ast
from pathlib import Path

from awgbot.agent.kernel.db import Kernel
from tests5.kit.arch import parsed

ROOT = Path(__file__).resolve().parents[2] / "awgbot"
# файл — почему он вправе назвать вид
ALLOWED = {
    "agent/kernel/state.py": "шов состояния: вид ключа — по реестру (`counters=not data`)",
    "agent/kernel/storebase.py": "основание хранилищ: передаёт слово модуля ядру",
    "agent/kernel/idem.py": "журнал ключей идемпотентности — счётчики",
    "agent/kernel/actlog.py": "журнал действий — счётчики",
    "agent/traffic/store/__init__.py": "хранилище трафика: передаёт слово опроса основанию",
    "agent/traffic/_poll.py": "опрос трафика — счётчики всей транзакцией",
    "agent/traffic/ops.py": "перенос расхода — счётчики внутри ухода устройства",
    "agent/routing/store/__init__.py": "история слота и счёт фидов — счётчики",
}


def _names_kind(call: ast.Call) -> bool:
    """Вызов `tx(...)` (метод или имя), который может объявить счётчик."""
    f = call.func
    if (f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else "") != "tx":
        return False
    for kw in call.keywords:
        if kw.arg is None:                                   # `**слова`: что в них, по тексту не узнать
            return True
        if kw.arg == "counters" and not (isinstance(kw.value, ast.Constant) and kw.value.value in (None, False)):
            return True
    return False


def _kernel_note(call: ast.Call) -> bool:
    """Вызов `<…kernel>.note(...)`: имя получателя — `kernel` с любыми подчёркиваниями (`self._kernel`, `k.kernel`)."""
    f = call.func
    if not (isinstance(f, ast.Attribute) and f.attr == "note"):
        return False
    owner = f.value
    name = owner.attr if isinstance(owner, ast.Attribute) else owner.id if isinstance(owner, ast.Name) else ""
    return name.strip("_") == "kernel"


def _files(found) -> list[str]:
    out = []
    for p in sorted(ROOT.rglob("*.py")):
        tree = parsed(p.read_text(encoding="utf-8"))
        if any(isinstance(n, ast.Call) and found(n) for n in ast.walk(tree)):
            out.append(p.relative_to(ROOT).as_posix())
    return out


def test_only_the_listed_writers_name_the_kind_of_a_frame():
    found = set(_files(_names_kind))
    assert found - set(ALLOWED) == set(), f"вид рамки называют вне перечня: {sorted(found - set(ALLOWED))}"
    assert set(ALLOWED) - found == set(), f"в перечне файлы без такого вызова: {sorted(set(ALLOWED) - found)}"
    assert all(why.strip() for why in ALLOWED.values())


def test_the_kernel_has_no_mark_after_the_writes():
    assert not hasattr(Kernel, "note"), "у ядра снова отметка вида после записей"
    assert _files(_kernel_note) == [], "отметка вида после записей"
