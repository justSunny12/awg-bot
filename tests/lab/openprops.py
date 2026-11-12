"""Свойства песочницы юнита процесса открытия — те же, что ставит служба хоста
(`core/zone/opener.py` `sandbox_props`), с потолком памяти по тем же числам, что
называет ей агент: размер пакета, снимок `rep.bin` и база (большая из названной и
базы снимка). Для сценариев стенда, которые запускают процесс открытия сами
(s04_open_sandbox, s13_big_base); каталог данных — `AWG_BOT_DATA_DIR`.

    python -m tests.lab.openprops <каталог установки> [<размер базы, байт>]

Печатает свойства по одному на строку (`-p`, `KEY=VALUE`, …).
"""
from __future__ import annotations

import os
import sys


def props(base: str, db_size: int = 0) -> list[str]:
    from awgbot.common import config
    from awgbot.common.rsvsize import open_memory_mb
    from awgbot.core.zone import opener, ops
    from awgbot.infra import rsvzone
    data = str(config.DATA_DIR)
    try:
        pkg = os.path.getsize(os.path.join(data, "reserve", "guest.pkg"))
    except OSError:
        pkg = 0
    rep_size, rep_db = rsvzone.rep_sizes()
    return opener.sandbox_props(base=base, data_dir=data, env_file=str(config.ENV_PATH or opener.APP_ENV_FILE),
                                run_dir=ops.RUN_DIR, var_dir=ops.VAR_DIR, state_dir=ops.STATE_DIR,
                                open_dir=opener.OPEN_DIR,
                                memory_mb=open_memory_mb(pkg, max(int(db_size or 0), rep_db), rep_size))


if __name__ == "__main__":
    print("\n".join(props(sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 0)))
