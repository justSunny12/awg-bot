"""_kernel.py — ядра и модуль AWG: в какие ядра машина может загрузиться без туннелей, версия модуля."""
from __future__ import annotations

import os
import re
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from awgbot.agent.gw.host.ops import Host

_KVER_RE: Final = re.compile(r"^(\d+)\.(\d+)\.(\d+)(.*)$")


def kernel_coverage(h: "Host", modules_root: str = "/lib/modules",
                    running: str | None = None) -> tuple[list[str], int]:
    """Ядра без модуля amneziawg среди ТЕХ, в которые эта машина может
    загрузиться: тот же вариант, что запущенное (суффикс после версии —
    Raspberry Pi OS кладёт в один пакет ядра всех плат: -v8, -2712, -v7l,
    и чужие здесь не загрузятся никогда), и не старше запущенного (назад
    не откатываемся). Смысл проверки — НОВОЕ ядро из apt до ребута: dkms
    молча пропускает ядро без headers, и ребут в него оставил бы шлюз без
    awg. Возвращает (без модуля, сколько ядер рассмотрено)."""
    f = h.p.files
    running = running or f.release()
    m = _KVER_RE.match(running)
    run_ver = tuple(int(x) for x in m.groups()[:3]) if m else None
    run_flavor = m.group(4) if m else ""
    missing: list[str] = []
    considered = 0
    kernels = sorted(
        d for d in f.glob(os.path.join(modules_root, "*")) if f.isdir(d))
    for kdir in kernels:
        name = os.path.basename(kdir)
        km = _KVER_RE.match(name)
        if run_ver is not None:
            if not km or km.group(4) != run_flavor:
                continue                     # ядро другой платы/варианта
            if tuple(int(x) for x in km.groups()[:3]) < run_ver:
                continue                     # старее запущенного — назад не идём
        considered += 1
        # БЕЗ рекурсии по дереву модулей: `**` обходил тысячи файлов на
        # каждое ядро, и панель на Pi рисовалась секунды. Модуль лежит в
        # известных местах: DKMS — updates/dkms, пакетная сборка — kernel/net.
        found = (f.glob(os.path.join(kdir, "updates", "dkms", "amneziawg.ko*"))
                 or f.glob(os.path.join(kdir, "kernel", "net", "amneziawg.ko*"))
                 or f.glob(os.path.join(kdir, "extra", "amneziawg.ko*")))
        if not found:
            missing.append(name)
    return missing, considered


def versions(h: "Host") -> tuple[str, str]:
    """(version, srcversion) модуля. version у сборок AWG ВРЁТ (тег 0828 нёс
    строку 0812) — различать сборки можно только по srcversion. Читает
    служба хоста; не ответила — пустые строки («не узнать» панель рисует
    так же, как прежде отказ modinfo), а в кэш статики такой ответ не идёт."""
    return h.p.facts.awg_module() or ("", "")
