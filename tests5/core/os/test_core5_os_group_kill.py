"""Программа, не уложившаяся в срок, снимается службой хоста вместе с потомками: она запущена в своей группе, и
сигнал идёт всей группе, а не одной программе.

Цена ошибки: скрипт поставки, снятый по сроку, оставляет жить запущенную им программу (`apt-get`, `dkms`,
`awg-quick`) — она дописывает файлы и держит замки после того, как служба хоста сочла прогон законченным, и
следующий прогон скрипта идёт поверх неё.
"""
from __future__ import annotations

import os
import signal

from awgbot.core.host.facts import PRUNE_S

from tests5.kit.core import outcome
from tests5.kit.core.system import alive

KERNEL = "awg-kernel-install.sh"


def test_a_program_cut_by_its_term_takes_its_child_with_it(core_system, core_as, core_scaled):
    core_scaled(PRUNE_S)
    pid_file = core_system.state / "forked.pid"
    core_system.script(KERNEL)
    core_system.program(KERNEL, handler="tests5.core.os._forks:fork_and_hang", state={"pid": str(pid_file)},
                        install=False)
    child = 0
    try:
        outcome.assert_ran(core_as("agent").call("host.awg_prune"), "timeout")
        child = int(pid_file.read_text(encoding="ascii"))
        [call] = core_system.calls(KERNEL)
        assert not alive(call.pid), "программа, не уложившаяся в срок, осталась жить"
        assert not alive(child), "потомок программы, снятой по сроку, остался жить"
    finally:
        if child and alive(child):
            os.kill(child, signal.SIGKILL)
