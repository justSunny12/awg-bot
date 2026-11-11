"""Режим AWG_JRN_EQUIV=1 не гниёт: сторож эквивалентности журнала данных пары
(tests/jrnequiv.py) прогоняется подпроцессом на малом наборе интеграционных файлов
разных областей — профили, устройства, передача устройства, пара, идентичность,
следование, переезд, хвост, возврат — и обязан быть зелёным на всех, кроме пробы,
и красным на пробе (tests/integration/test_jrn_equiv_probe.py: решение записано
сырым соединением).

Цена ошибки: режим, который никто не гоняет, ломается молча — сторож перестаёт
понимать устройство журнала (таблицы владельцев, строки, общие для пары, следование)
и падает на каждом тесте, его перестают запускать, и запись решения мимо журнала —
следующий в отъезде решает по базе, которой у держателя нет, — проходит незамеченной.
Проба отдельно ловит обратное: сторож, который ничего не сравнивает, зеленел бы всегда.
"""
from __future__ import annotations

import os
import pathlib
import re
import subprocess
import sys

from tests import jrnequiv

ROOT = pathlib.Path(__file__).resolve().parents[2]

FILES = (
    "tests/integration/test_services_block_client.py",     # профили
    "tests/integration/test_services_devices.py",          # устройства
    "tests/integration/test_guest_role.py",                # передача устройства
    "tests/integration/test_services_friend.py",
    "tests/integration/test_reserve_pairing.py",           # пара
    "tests/integration/test_reserve_identity_pair.py",     # идентичность в журнале пары
    "tests/integration/test_reserve_jrn_follow_pair.py",   # следование
    "tests/integration/test_reserve_move.py",              # переезд
    "tests/integration/test_reserve_jrn_undo.py",          # хвост старой эпохи
    "tests/integration/test_reserve_return.py",            # возврат
)
PROBE = "tests/integration/test_jrn_equiv_probe.py::test_a_raw_write_of_a_decision_is_caught_by_the_equivalence_guard"
LIMIT_S = 240          # набор идёт секунд 20; запас — на загруженную машину полного прогона


def test_the_equivalence_mode_is_green_on_a_sample_and_catches_the_probe(tmp_path):
    env = {**os.environ, "AWG_JRN_EQUIV": "1", "AWG_JRN_PROBE": "1"}
    env.pop("PYTEST_XDIST_WORKER", None)
    env.pop("PYTEST_ADDOPTS", None)
    cmd = [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-n", "0", "-rfE",
           "--basetemp", str(tmp_path / "run"), *FILES, PROBE.split("::")[0]]
    res = subprocess.run(cmd, cwd=ROOT, env=env, capture_output=True, text=True, timeout=LIMIT_S)
    out = res.stdout + res.stderr
    tail = "\n".join(out.splitlines()[-40:])
    bad = sorted(set(re.findall(r"^(?:FAILED|ERROR) (\S+?)(?: - .*)?$", out, flags=re.M)))
    assert bad == [PROBE], f"режим AWG_JRN_EQUIV=1 на наборе: упало {bad}, ждали только пробу (rc={res.returncode}):\n{tail}"
    assert res.returncode == 1, f"код прогона {res.returncode}, ждали 1 (упала только проба):\n{tail}"
    assert jrnequiv.FAIL_HEAD in out and jrnequiv.PROBE_NAME in out, \
        f"проба упала не на стороже журнала (запись сырым соединением им не названа):\n{tail}"
