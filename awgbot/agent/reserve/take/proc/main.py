"""main.py — вход программы процесса открытия (`awg-bot reserve open`): разбор аргументов и входа, настоящие швы,
сборка, код выхода.

    awg-bot reserve open --input <файл> [--line <файл>]   так запускает служба хоста (юнит с песочницей)
    echo '<JSON>' | awg-bot reserve open                 руками, root: вход — первая строка stdin

Вход не прочитан или не по форме — `fail input`, ручной запуск на непустом хранилище — `fail store` строкой stdout и
код 1 (номера открытия ещё нет — агенту не сказать: итог он узнает по коду завершения юнита).

Чего модулю резерва не собрать самому (исполнения чужих модулей), даёт вызывающий объектом `api.GuestDb`:
хранилище журнала над файлом базы гостя (`journal.store.build(kernel над этим файлом, реестр, сторона счётчиков
traffic этой базы, каталог журнала гостя, guest=True).opener()`) и номер администратора по ней (`identity`). Пути —
переменными окружения со значениями поставки по умолчанию; имена на диске гостя — `guest.layout`.
"""
from __future__ import annotations

import os
import sys
import time
from typing import Final, Mapping, Sequence

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.host import HostClient
from awgbot.agent.reserve.guest import layout
from awgbot.agent.reserve.package import build as package_build
from awgbot.agent.reserve.pair.keys import build as keys_build
from awgbot.agent.reserve.record.net import NetHttp
from awgbot.agent.reserve.take.proc.api import GuestDb
from awgbot.agent.reserve.take.proc.build import build
from awgbot.agent.reserve.take.proc.fail import Fail
from awgbot.agent.reserve.take.proc.model import Exit, ProcPaths, Started
from awgbot.agent.reserve.take.proc.seams import AgentSteps, FileIntake, NetDns
from awgbot.agent.reserve.take.proc._host.core import CoreProcHost
from awgbot.agent.serve import SOCK as AGENT_SOCK
from awgbot.common.dnsauth import Names
from awgbot.proto.transport.sync import SyncClient

CORE_SOCK: Final = "/run/awg-core/core.sock"
AGENT_DATA: Final = "/var/lib/awg-bot"         # каталог данных агента: процессу виден только пакет и журнал второй стороны
STORE: Final = "/run/awg-bot-guest"            # хранилище гостя в памяти
GUEST_DISK: Final = "/var/lib/awg-bot-guest"   # диск гостя: снимок базы и журнал данных под его ключом


def paths_of(env: Mapping[str, str]) -> ProcPaths:
    data = env.get("AWG_BOT_DATA_DIR") or AGENT_DATA
    disk = env.get("AWG_GUEST_DISK") or GUEST_DISK
    return ProcPaths(pkg=f"{data}/reserve/guest.pkg", keep_jrn=f"{data}/reserve/jrn",
                     store=env.get("AWG_GUEST_STORE") or STORE, rep=f"{disk}/{layout.DISK_REP}",
                     guest_jrn=f"{disk}/{layout.DISK_JRN}")


def args_of(argv: Sequence[str]) -> tuple[str | None, str | None]:
    """`--input <файл>` и `--line <файл>` — их называет служба хоста; иное — `Fail("input")`."""
    got: dict[str, str] = {}
    rest = list(argv)
    while rest:
        flag = rest.pop(0)
        if flag not in ("--input", "--line") or not rest or flag in got:
            raise Fail("input")
        got[flag] = rest.pop(0)
    return got.get("--input"), got.get("--line")


def main(argv: Sequence[str], *, guest: GuestDb, env: Mapping[str, str] = os.environ) -> Exit:
    clock, mono, sleep = Clock(), time.monotonic, time.sleep
    paths = paths_of(env)
    try:
        input_file, line_file = args_of(argv)
        intake = FileIntake(input_file, line_file, store=paths.store, mono=mono, sleep=sleep)
        data = intake.data()
    except Fail as e:
        print(f"fail {e.code}", flush=True)
        return 1
    started = Started(oid=data.oid, kind=data.kind, at=clock.moment())
    steps = AgentSteps(SyncClient(env.get("AWG_AGENT_SOCK") or AGENT_SOCK, part="open", via="agent"), started,
                       mono=mono, sleep=sleep)
    client = HostClient.connect(env.get("AWG_CORE_SOCK") or CORE_SOCK)
    try:
        dns = NetDns(Names(monotonic=mono), NetHttp(), clock, mono)
        proc = build(intake, steps, CoreProcHost(client, mono=mono), dns, keys_build.boxes(), package_build.seal(),
                     guest, clock, mono=mono, sleep=sleep, paths=paths)
        return proc.run(data)
    finally:
        client.close()
        sys.stdout.flush()


__all__ = ["AGENT_DATA", "CORE_SOCK", "GUEST_DISK", "STORE", "args_of", "main", "paths_of"]
