"""
rsvzonedrop.py — снятие гостевой зоны резерва службой хоста для скриптов
поставки: возврат на прежнюю версию со снимком данных (install/lib/prevzone.sh)
зовёт его перед подменой кода, пока служба хоста этой версии ещё работает.

    bot_tool tools.rsvzonedrop

Режимы --teardown и --wipe скрипта зоны — тем же вызовом службы хоста, что у
бота (infra/rsvzone): пути и подсети зоны — из настроек установки, задания зоны
служба хоста ведёт по одному. Код 0 — оба режима прошли; 1 — какой-то отказал
(причина в stderr): вызвавший снимает зону скриптом напрямую. Сети и Telegram
не трогает, базу не открывает.
"""
from __future__ import annotations

import sys


def main(argv: list[str] | None = None) -> int:
    try:
        from awgbot.infra import rsvzone
    except Exception as e:                                # noqa: BLE001 — код установки не поднялся
        print(f"зона резерва: {e}", file=sys.stderr)
        return 1
    rc = 0
    # оба режима — и после отказа первого: --wipe снимает и то, что --teardown не успел
    for step in (rsvzone.teardown, rsvzone.wipe):
        try:
            step()
        except Exception as e:                            # noqa: BLE001 — служба хоста не ответила или режим отказал
            print(f"зона резерва: {e}", file=sys.stderr)
            rc = 1
    return rc


if __name__ == "__main__":
    sys.exit(main())
