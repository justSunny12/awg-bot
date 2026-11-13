"""Зонды кворума службы хоста командой для стенда: несколько голосующих на одной ВМ,
каждый в своём сетевом пространстве со своим пространством зондов и каталогом.

Те же операции, что у службы хоста (`awgbot/core/zone/quo`), над настоящим хостом
(`LinuxHost`), а пространство и каталог — из окружения: `QUO_NS` (`awg-quo`),
`QUO_CONF_DIR` (`/var/lib/awg-bot/quorum`), `QUO_PORT` (8789), `QUO_IF` (имя
интерфейса для `--up`; иначе имя файла без `.conf`), `QUO_SELFTEST_PORT` (45998).
Вывод и код — как у операции: строки итога в stdout, «ОШИБКА: …» в stderr, код 0 или
1; неверный вызов — код 2.

    nsenter --net=/run/netns/lab-B env QUO_NS=awg-quo-B QUO_CONF_DIR=/var/lib/awglab-quo/B/quo \\
        QUO_IF=awgqah python -m tests.lab.quocli --up /var/lib/awglab-quo/B/awgqah.conf
    python -m tests.lab.quocli --status | --down <имя> | --wipe | --selftest
"""
from __future__ import annotations

import os
import sys

USAGE = "использование: quocli --up <conf>|--down <имя>|--wipe|--status|--selftest"
BUDGET = 120.0


def main(argv: list[str]) -> int:
    from awgbot.core.os.host import LinuxHost
    from awgbot.core.zone.quo.probe import Probes
    from awgbot.core.zone.quo.steps import Late
    from tests.lab.quoselftest import PORT, selftest

    mode, arg = (argv[0] if argv else ""), (argv[1] if len(argv) > 1 else "")
    host = LinuxHost()
    probes = Probes(host, os.environ.get("QUO_NS") or "awg-quo")
    folder = os.environ.get("QUO_CONF_DIR") or "/var/lib/awg-bot/quorum"
    port = int(os.environ.get("QUO_PORT") or 8789)
    try:
        if mode == "--up":
            if not arg or not os.path.isfile(arg):
                print("ОШИБКА: нет файла конфига", file=sys.stderr)
                return 1
            name = os.environ.get("QUO_IF") or os.path.basename(arg).removesuffix(".conf")
            with open(arg, encoding="utf-8") as f:
                got = probes.up(folder, port, name, f.read(), BUDGET)
        elif mode == "--down":
            got = probes.down(folder, port, arg, BUDGET)
        elif mode == "--wipe":
            got = probes.wipe(folder, BUDGET)
        elif mode == "--status":
            got = probes.status(folder, BUDGET)
        elif mode == "--selftest":
            got = selftest(host, port=int(os.environ.get("QUO_SELFTEST_PORT") or PORT))
        else:
            print(USAGE)
            return 2
    except Late:
        print(f"ОШИБКА: {mode} не уложился в {int(BUDGET)} с", file=sys.stderr)
        return 1
    sys.stdout.write(got.out)
    sys.stderr.write(got.err)
    return got.code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
