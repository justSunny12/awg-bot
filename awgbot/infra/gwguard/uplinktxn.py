"""uplinktxn.py — транзакция аплинка: разбор итога скрипта и путь конфига. Сами
шаги (`--uplink`, `--uplink-commit`/`--uplink-revert`) и замок обвязки на всю
транзакцию — у core (`gwguard/script.py`: `uplink_begin`, `uplink_finish`)."""
from __future__ import annotations

from awgbot.common import config

APPLY_LOCK_PATH = "/run/awg-gw-apply.lock"   # замок обвязки: его держит core, тот же flock берёт скрипт


def uplink_applied_how(out: str) -> str:
    """unchanged | installed | refused | committed | reverted | пусто — по строке «uplink: …»."""
    for line in reversed(out.splitlines()):
        if line.startswith("uplink: "):
            return line[8:].strip()
    return ""


def uplink_conf_path(uplink_if: str) -> str:
    return f"{config.GW_CONF_DIR}/{uplink_if}.conf"
