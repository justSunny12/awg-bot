"""Свойства песочницы юнита процесса открытия — те же, что ставит служба хоста
(`core/zone/opener.py` `sandbox_props`), с потолком памяти по тем же числам, что
называет ей агент: размер пакета, снимок `rep.bin` и база (большая из названной и
базы снимка). Для сценариев стенда, которые запускают процесс открытия сами
(s04_open_sandbox, s13_big_base); каталог данных — `AWG_BOT_DATA_DIR`.

    python -m tests.lab.openprops [--lab-core] <каталог установки> [<размер базы, байт>]

Печатает свойства по одному на строку (`-p`, `KEY=VALUE`, …). `--lab-core` — с добавками
стенда `lab_core`: core стенда живёт в процессе открытия (tests/lab/rsvopen_lab.py) и сам
монтирует хранилище, меняет владельцев файлов гостя, поднимает пространство зоны и юниты
гостя — на хосте это делает служба хоста вне песочницы, а песочница юнита эти права снимает.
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


def lab_core(env_file: str) -> list[str]:
    """Добавки стенда к песочнице процесса открытия, у которого core в своём процессе: права root
    (CapabilityBoundingSet opener.OPEN_CAPS — без смены владельца и монтирования), пространства
    (RestrictNamespaces), sysctl зоны (ProtectKernelTunables) и systemd хоста (NO_SYSTEMD в
    InaccessiblePaths — перечень сбрасывается, файл окружения сервера остаётся закрытым)."""
    return ["-p", "CapabilityBoundingSet=~", "-p", "RestrictNamespaces=no", "-p", "ProtectKernelTunables=no",
            "-p", "InaccessiblePaths=", "-p", f"InaccessiblePaths=-{env_file}"]


if __name__ == "__main__":
    args = sys.argv[1:]
    lab = bool(args) and args[0] == "--lab-core"
    if lab:
        args = args[1:]
    out = props(args[0], int(args[1]) if len(args) > 1 else 0)
    if lab:
        from awgbot.common import config
        from awgbot.core.zone import opener
        out += lab_core(str(config.ENV_PATH or opener.APP_ENV_FILE))
    print("\n".join(out))
