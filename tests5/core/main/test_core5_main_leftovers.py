"""Остатки записей подменой, оборванных прежним процессом (SIGKILL, питание), — прочь на старте службы
хоста, до открытия сокета (шаг `restore`), во всех каталогах, куда она пишет файлы подменой; принятый образ
пишется после «перезагрузки» с тем же номером процесса.

Цена ошибки: остаток `.<имя>.<pid>.<хвост>.tmp` с закрытым ключом остаётся в каталоге конфигов AWG навсегда
и уходит в снимок данных; уборка после открытия сокета снимает файл идущего вызова; уборка, сверяющая номер
процесса, пропускает файл прежнего процесса с тем же номером (после перезагрузки он повторяется); временное
имя принятого образа без хвоста отказывает каждой записи ресурса после перезагрузки.
"""
from __future__ import annotations

import logging
import os
from pathlib import Path

from awgbot.core.desired import Desired

from tests5.kit.core import assembly
from tests5.kit.core.system import AWG_DIR, CORE_STATE

PID = os.getpid()
DIRS = (AWG_DIR, f"{CORE_STATE}/iface", f"{CORE_STATE}/desired", "/var/lib/awg-gw", "/etc/awg-gw",
        "/etc/systemd/system", "/etc/nftables.d")


def _plant(system):
    """Остатки (в том числе с номером этого процесса) и рядом рабочие и чужие файлы."""
    left, kept = [], []
    for folder in DIRS:
        left.append(f"{folder}/.wg0.conf.{PID}.0a1b2c3d.tmp")
        left.append(f"{folder}/.x.json.{PID + 1}.ffffffff.tmp")
        kept += [f"{folder}/keep.conf", f"{folder}/.keep.tmp", f"{folder}/.keep.{PID}.tmp", f"{folder}/.k.1.XYZ12345.tmp"]
    left += [f"{CORE_STATE}/link/link-{PID}-1.conf", f"{CORE_STATE}/link/uplink-{PID + 1}-7.conf",
             f"{CORE_STATE}/link/.link-{PID}-2.conf.{PID}.00000000.tmp"]
    for path in (*left, *kept):
        system.file(path, "PrivateKey = DUMMY\n", 0o600)
    system.dir(f"{CORE_STATE}/link/sub", 0o700)
    return left, kept


def test_the_start_takes_the_leftovers_before_the_socket_and_leaves_the_rest(core_system, core_env, caplog):
    core = assembly.assemble(core_env)
    try:
        left, kept = _plant(core_system)
        caplog.set_level(logging.WARNING, logger="awgbot.core")
        core.restore()                                 # шаг старта до открытия сокета
        assert [p for p in left if core_system.exists(p)] == [], "остаток записи пережил старт"
        assert all(core_system.exists(p) for p in kept), "уборка сняла рабочий или чужой файл"
        assert core_system.exists(f"{CORE_STATE}/link/sub"), "уборка сняла каталог"
        counts = [r.args for r in caplog.records if r.args and r.args[-1] == len(left)]
        assert counts, "одной строки журнала с числом убранного нет"
        assert not any("PrivateKey" in r.getMessage() or CORE_STATE in r.getMessage() for r in caplog.records)
        again, _ = _plant(core_system)
        core.settle()                                  # после открытия сокета идут вызовы — их файлы не трогаем
        assert all(core_system.exists(p) for p in again), "уборка записей подменой идёт после открытия сокета"
    finally:
        assembly.close(core)


def test_a_clean_start_writes_no_log_line(core_system, core_env, caplog):
    core = assembly.assemble(core_env)
    try:
        caplog.set_level(logging.WARNING, logger="awgbot.core")
        core.restore()
        assert not [r for r in caplog.records if r.args and isinstance(r.args[-1], int) and r.args[-1] == 0]
    finally:
        assembly.close(core)


def test_an_image_is_written_after_a_restart_with_the_same_process_number(tmp_path: Path):
    root = tmp_path / "desired"
    root.mkdir(mode=0o700)
    (root / f".fw.json.json.{PID}.tmp").write_text("{")       # прежнее имя без хвоста — от того же номера
    (root / f".fw.json.{PID}.tmp").write_text("{")
    store = Desired(root)
    store.open()
    applied = store.put("fw.json", {"a": 1}, 1, lambda _prev: None)
    assert applied.changed and store.get("fw.json") is not None
