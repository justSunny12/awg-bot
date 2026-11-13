"""Сторожа-потолки: данные мимо владельца — прежняя база в агенте и ключ состояния у невладельца.

- Прежняя база в агенте: вызов метода у приёмника с именем `db` (`self.db.<метод>(`,
  `<x>.db.<метод>(`, `db.<метод>(` — в том числе порт `StateDb`, который приходит параметром `db`)
  в `awgbot/agent/**`. Объект базы прежнего слоя — один на все области: тело модуля, зовущее
  его методы, читает и пишет чужие таблицы мимо договоров их владельцев. Хранилища модулей
  (`store.py`, пакеты `store/`) и ядро агента не считаются — они и есть место, где модуль
  ходит к своим таблицам. Счёт — по модулям агента.
- Ключ состояния у невладельца: место в `awgbot/**`, где ключ пишет или читает модуль,
  который по реестру `awgbot/proto/owners.toml` не владелец таблицы ключа (и не его подмодуль)
  и не назван в её `reads`. Разбор — тот же, что у сторожа реестра (`tests/statekeys.py`):
  методы базы `get_state`/`get_state_json`/`set_state` и хранилище модуля `store.get/put/…`
  с видимым ключом. Закрытый перечень «файл ключ запись|чтение» —
  `tests/fixtures/arch_down_state_keys.txt`. Вне сторожа: места, где ключ приходит параметром
  (их держит сторож реестра), обращения к шву состояния и обёртки резерва над ним, снятые ключи,
  команды `tools/`.

Цена ошибки: у ключа два писателя с разными правилами — значение прыгает, решение по нему
(активный шлюз, отметка месячного сброса, очередь писем) принимается по чужой записи; при
раскладке состояния по таблицам владельцев чужое место читает пустое. Перечень и потолки
только убывают.
"""
from __future__ import annotations

import ast
from pathlib import Path
from typing import Iterable, Mapping

import pytest

from awgbot.proto import owners
from tests import statekeys
from tests.archkit import ROOT, Place, ceiling_problems, closed_list_problems, last_name, planted, product_trees

pytestmark = pytest.mark.unit

AGENT = "awgbot/agent/"
KEYS_LIST = ROOT / "tests" / "fixtures" / "arch_down_state_keys.txt"

# вызовов методов у приёмника `db`, по модулям агента — только вниз
LEGACY_DB = {"awgbot/agent/backups": 12, "awgbot/agent/gw": 134, "awgbot/agent/reserve": 291,
             "awgbot/agent/slots": 4, "awgbot/agent/updates": 21}
KEYS_CEILING = 41                                       # строк «файл ключ запись|чтение» — только вниз


def _is_store(rel: str) -> bool:
    bits = rel.split("/")
    return bits[-1] == "store.py" or "store" in bits[3:-1]


def legacy_db_calls(trees: Mapping[str, ast.Module]) -> list[Place]:
    """Вызовы `<…>.db.<метод>(…)` и `db.<метод>(…)` в модулях агента вне хранилищ и ядра."""
    out = []
    for rel, tree in trees.items():
        if not rel.startswith(AGENT) or rel.startswith(AGENT + "kernel/") or _is_store(rel):
            continue
        for node in ast.walk(tree):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and last_name(node.func.value) == "db"):
                out.append(Place(rel, node.lineno, f"{ast.unparse(node.func.value)}.{node.func.attr}"))
    return out


def _within(module: str, owner: str) -> bool:
    return module == owner or module.startswith(owner + ".")


def foreign_key_uses(uses: Iterable[statekeys.Use], reg: owners.Registry) -> set[str]:
    """Строки «файл форма-ключа запись|чтение»: ключ назван модулем `awgbot/**`, который
    не владелец его таблицы и не в её `reads`."""
    out = set()
    for use in uses:
        rel = use.where.split("::")[0]
        if not rel.startswith("awgbot/"):
            continue
        module = ".".join(Path(rel).with_suffix("").parts[1:])
        for key in use.keys:
            form = reg.find_state(key)
            if form is None or form.retired:
                continue
            record = reg.find("state", form.table)
            allowed = (form.owner, *(record.reads if record is not None else ()))
            if not any(_within(module, m) for m in allowed):
                out.add(f"{rel} {form.form} {'запись' if use.write else 'чтение'}")
    return out


@pytest.fixture(scope="module")
def reg() -> owners.Registry:
    return owners.load()


# ── потолки ─────────────────────────────────────────────────────────────────

def test_calls_of_the_legacy_database_from_agent_modules_only_go_down():
    grown, slack = ceiling_problems(legacy_db_calls(product_trees()), LEGACY_DB)
    assert not grown, ("модуль агента зовёт метод общей базы прежнего слоя — к своим таблицам он ходит своим "
                       "хранилищем, к чужим — договором владельца:\n" + grown)
    assert not slack, slack


def test_state_keys_touched_by_a_non_owner_are_a_closed_list(reg):
    found = foreign_key_uses(statekeys.Scan().uses(), reg)
    grown, gone = closed_list_problems(found, KEYS_LIST, KEYS_CEILING)
    assert not grown, ("ключ состояния пишет или читает не владелец из owners.toml — попроси владельца операцией "
                       "его договора («файл ключ запись|чтение»):\n" + grown)
    assert not gone, gone


# ── сторож видит подложенное ────────────────────────────────────────────────

def test_the_guard_sees_planted_calls_of_the_legacy_database():
    trees = planted(awgbot__agent__x__a="def f(self, db, n):\n    self.db.get_state('k')\n"
                                        "    n.p.db.jrn_meta()\n    db.set_state('k', 1)\n"
                                        "    return self.db, self.dbx.get(), db_path.exists()\n",
                    awgbot__agent__x__store="def f(self):\n    return self.db.execute('select 1')\n",
                    awgbot__agent__x__store__rows="def f(db):\n    return db.execute('select 1')\n",
                    awgbot__agent__kernel__db="def f(db):\n    return db.execute('select 1')\n",
                    awgbot__domain__b="def f(db):\n    return db.get_state('k')\n")
    assert sorted((p.line, p.what) for p in legacy_db_calls(trees)) == [
        (2, "self.db.get_state"), (3, "n.p.db.jrn_meta"), (4, "db.set_state")]


def _use(rel: str, key: str, write: bool) -> statekeys.Use:
    return statekeys.Use(f"{rel}::f", 1, write, (key,), repr(key))


def test_the_guard_sees_a_planted_key_at_a_non_owner(reg):
    """Ключи взяты из реестра: активный шлюз — у маршрутизации, снимок слота — у слотов."""
    uses = [_use("awgbot/agent/reserve/rfpeer/slot.py", "routing_active_gateway", True),
            _use("awgbot/agent/reserve/rfpeer/slot.py", "routing_active_gateway", False),
            _use("awgbot/domain/services/x.py", "gwlink_snap_3", False),
            _use("awgbot/agent/routing/_active.py", "routing_active_gateway", True),      # владелец
            _use("awgbot/agent/slots/link/_snap.py", "gwlink_snap_3", True),              # подмодуль владельца
            _use("tools/x.py", "routing_active_gateway", True),                           # команды — вне сторожа
            _use("awgbot/domain/services/x.py", "no_such_key_at_all", True),              # ключа нет в реестре
            statekeys.Use("awgbot/domain/services/x.py::f", 1, True, (), "key")]          # ключ параметром
    assert foreign_key_uses(uses, reg) == {
        "awgbot/agent/reserve/rfpeer/slot.py routing_active_gateway запись",
        "awgbot/agent/reserve/rfpeer/slot.py routing_active_gateway чтение",
        "awgbot/domain/services/x.py gwlink_snap_N чтение"}


def test_a_module_named_in_reads_is_not_a_stranger():
    reg = owners.parse('[state.st_x]\nowner = "agent.x"\nreads = ["agent.y"]\nkeys = ["x_mark"]\n')
    uses = [_use("awgbot/agent/y/ops.py", "x_mark", False), _use("awgbot/agent/z/ops.py", "x_mark", False)]
    assert foreign_key_uses(uses, reg) == {"awgbot/agent/z/ops.py x_mark чтение"}
