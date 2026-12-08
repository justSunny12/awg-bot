"""`fw.gw_local_put` — отказ чтения тот же, что у `gw_local`; правки разных полей разом не теряют друг друга.

Цена ошибки: файл на месте каталога `/etc/awg-gw` у записи — «файла нет», у чтения — отказ чтения: одно
состояние с двумя причинами, агент разбирает их по-разному; две правки, прочитавшие один текст, — вторая
запись стирает поле первой (SSH-доступ снаружи теряет порт или список).
"""
from __future__ import annotations

import threading

from awgbot.core.fw.model import GwLocal

from tests5.kit.core import outcome

FW_ENV = "/etc/awg-gw/firewall.env"


def test_a_file_in_place_of_the_directory_is_failed_read_for_both(core_gateway, core_system, core_as):
    core_system.file("/etc/awg-gw", "not a directory\n")
    agent = core_as("agent")
    outcome.assert_refusal(agent.refused("fw.gw_local"), "failed", "read")
    outcome.assert_refusal(agent.refused("fw.gw_local_put", patch=GwLocal(ssh_port=2200)), "failed", "read")
    assert core_system.read("/etc/awg-gw") == b"not a directory\n", "файл на месте каталога тронут"


def test_two_puts_of_different_fields_at_once_both_land(core_gateway, core_system, core_as):
    core_system.dir("/etc/awg-gw")
    agent = core_as("agent")
    agent.call("fw.gw_local")                                      # сборка и старт — до потоков
    start = threading.Barrier(2)
    errors: list[BaseException] = []

    def put(patch_of):
        try:
            own = core_as("agent")                                 # соединение на поток
            start.wait()
            for n in range(1, 21):
                own.call("fw.gw_local_put", patch=patch_of(n))
        except BaseException as e:                                 # noqa: BLE001 — поднимет основной поток
            errors.append(e)

    ts = [threading.Thread(target=put, args=(lambda n: GwLocal(ssh_port=2200 + n),)),
          threading.Thread(target=put, args=(lambda n: GwLocal(admin_ips_extra=(f"10.9.1.{n}",)),))]
    for t in ts:
        t.start()
    for t in ts:
        t.join(60)
    assert not errors, errors
    got = agent.call("fw.gw_local")
    assert (got.ssh_port, got.admin_ips_extra) == (2220, ("10.9.1.20",)), got
