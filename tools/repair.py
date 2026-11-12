"""
tools/repair.py — `awg-bot repair` на шлюзе: восстановить обвязку шлюза — то же,
что «🚑 Восстановить» в чате бота шлюза.

Правила шлюза (маскарад, изоляция, метка) переставляются заново, линк
переподнимается: если линк несёт VPN-транзит, РФ-доступ у всех прервётся на
секунды. Параллельно с документом конфигурации от сервера AWG не идёт — ждёт
его. Итог — словами; не вышло — причина и код 1. Коды: 0 — готово, 1 — не
вышло или отказ, 2 — не по форме, 3 — служба не принимает команды.
"""
from __future__ import annotations

import sys

from awgbot.proto.errors import RemoteError
from tools import agentcli

USAGE = "usage: awg-bot repair"
OP = "gw.repair"


def main(argv: list[str] | None = None, *, caller: agentcli.Keyed | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args and args[0] in ("-h", "--help", "help"):
        print(__doc__.strip())
        return agentcli.RC_OK
    if args:
        agentcli.say(USAGE)
        return agentcli.RC_USAGE
    try:
        link = caller if caller is not None else agentcli.connect()
        print("Переставляю правила шлюза и переподнимаю линк…", flush=True)
        done = agentcli.gw(link).repair()
    except agentcli.Absent as e:
        agentcli.say(agentcli.absent_text(e))
        return agentcli.RC_ABSENT
    except RemoteError as e:
        agentcli.say(agentcli.refusal(OP, e, host="шлюза"))
        return agentcli.RC_REFUSED
    if not done.ok:
        agentcli.say(f"⚠️ не вышло: {done.why or 'причина не названа'} — здоровье шлюза: "
                     "sudo awg-bot call gw.health, повтори через минуту")
        return agentcli.RC_REFUSED
    print("Готово")
    return agentcli.RC_OK


if __name__ == "__main__":
    sys.exit(main())
