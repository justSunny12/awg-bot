"""Эталоны вызовов скриптов поставки: настоящий скрипт целиком под подставными
программами, снимок прогона сверяется с эталоном байт в байт.

Снимок — журнал вызовов подмен (команда, ввод `nft -f -`, файлы `nft -f`/`awg setconf`,
код), дерево файлов под временным корнем хоста, код выхода, stdout и stderr; обвязка и
нормализация — tests5/kit/shkit.py, случаи — tests/shcases/, эталоны —
tests5/fixtures/shsnap/<скрипт>/<режим>.<случай>.json. Переснять (только вместе с
осознанной правкой скрипта, расхождение объясняется в сообщении коммита):
`python -m tests5.scripts.links.test_shsnap [скрипт…]`.

Цена ошибки: скрипты обвязки ставят таблицы nft, правила iptables, интерфейсы и юниты
на сервере AWG и на шлюзах. Перенос их вызовов в Python или правка помощника `run`,
которые незаметно переставили два вызова, потеряли флаг или правило, — на хосте
это линк, не поднявшийся после смены ключей, пользователи без DNS или открытая в
локальную сеть пересылка; на машине разработки такое видно только здесь.
"""
from __future__ import annotations

import dataclasses
import difflib
import sys
from pathlib import Path

import pytest

from tests5.kit.shcases import all_cases
from tests5.kit.shcases.resolver import MAINPID, bound
from tests5.kit.shkit import SNAP, UTILS, Case, ShkitError, dumps, rule, run_case

pytestmark = pytest.mark.unit

CASES = all_cases()


def _diff(want: str, got: str) -> str:
    lines = list(difflib.unified_diff(want.splitlines(), got.splitlines(), "эталон", "прогон", lineterm="", n=2))
    return "\n".join(lines[:120]) + ("\n…" if len(lines) > 120 else "")


@pytest.mark.parametrize("case", CASES, ids=[f"{c.stem}/{c.name}" for c in CASES])
def test_the_script_run_matches_its_etalon(case: Case, tmp_path):
    got = dumps(run_case(case, tmp_path))
    assert case.path.is_file(), f"нет эталона {case.path.relative_to(SNAP.parents[2])} — сними: python -m tests5.scripts.links.test_shsnap"
    want = case.path.read_text(encoding="utf-8")
    assert got == want, (f"{case.stem} {case.name}: прогон разошёлся с эталоном "
                         f"(переснять — python -m tests5.scripts.links.test_shsnap {case.script}):\n{_diff(want, got)}")


def test_case_names_are_unique():
    seen: dict[Path, Case] = {}
    for c in CASES:
        assert c.path not in seen, f"два случая с одним эталоном: {c.path.name}"
        seen[c.path] = c


def test_no_etalon_carries_a_message_of_a_base_utility():
    """Сообщения базовых утилит (`touch`, `cp`, `rm` …) у BSD (macOS) и GNU (Linux) разные: эталон с таким сообщением
    снят на одной системе и на другой всегда красный — случай прячет то, чего на хосте не бывает (нет каталога, файла)."""
    import json
    bad = []
    for p in sorted(SNAP.rglob("*.json")):
        err = json.loads(p.read_text(encoding="utf-8")).get("stderr", [])
        bad += [f"{p.relative_to(SNAP)}: {ln}" for ln in err if ln.split(":", 1)[0] in UTILS]
    assert bad == [], bad


def test_there_is_no_etalon_without_a_case():
    want = {c.path for c in CASES}
    have = set(SNAP.rglob("*.json"))
    assert have <= want, f"эталоны без случая: {sorted(str(p.relative_to(SNAP)) for p in have - want)}"


def test_two_runs_of_the_same_case_give_the_same_snapshot(tmp_path):
    """Нормализация полна: каталог прогона, pid, временные имена, ключи и числа
    обфускации не просачиваются — второй прогон в другом каталоге совпадает."""
    case = next(c for c in CASES if c.stem == "routing-link-setup" and c.name == "apply.fresh")
    a = dumps(run_case(case, tmp_path / "a"))
    b = dumps(run_case(case, tmp_path / "b"))
    assert a == b, _diff(a, b)


def test_a_network_tool_without_its_own_rule_fails_the_run(tmp_path):
    """Сетевая утилита, которую случай не подменил правилом, — провал прогона, а не
    молчаливый код 1: иначе эталон закрепил бы ветку «сети нет» как норму."""
    case = Case("awg-resolver-setup.sh", "probe", ("install", "10.8.1.1"),
                rules=(rule("systemctl list-unit-files*", out="dnsmasq.service enabled\n"), MAINPID,
                       bound("10.8.1.1")))   # экземпляр поднялся и занял адрес — дальше проверка ответа
    with pytest.raises(ShkitError, match="сетевая утилита без подмены"):
        run_case(case, tmp_path)


def test_a_program_missing_from_fakes_and_utils_fails_the_run(tmp_path):
    """Программа, которой нет ни среди подмен, ни среди утилит, — провал: PATH
    обрезан, и `not found` в эталоне был бы ложной веткой «не установлено»."""
    known = next(c for c in CASES if c.stem == "routing-host-setup" and c.name == "apply.dummy")
    case = dataclasses.replace(known, name="probe", absent=("ip",))
    with pytest.raises(ShkitError, match="программы нет"):
        run_case(case, tmp_path)


def _rewrite(names: list[str]) -> int:
    import tempfile
    n = 0
    for c in CASES:
        if names and c.script not in names and c.stem not in names:
            continue
        with tempfile.TemporaryDirectory(prefix="shsnap-") as d:
            text = dumps(run_case(c, Path(d)))
        c.path.parent.mkdir(parents=True, exist_ok=True)
        c.path.write_text(text, encoding="utf-8")
        n += 1
    return n


if __name__ == "__main__":
    print(f"эталонов вызовов: {_rewrite(sys.argv[1:])} — {SNAP.relative_to(SNAP.parents[2])}")
