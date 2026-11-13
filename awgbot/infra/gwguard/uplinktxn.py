"""uplinktxn.py — транзакция аплинка: слово итога скрипта и путь конфига. Сами
шаги (`--uplink`, `--uplink-commit`/`--uplink-revert`) и замок обвязки на всю
транзакцию — у core (`gwguard/script.py`: `uplink_begin`, `uplink_finish`)."""
from __future__ import annotations

from awgbot.common import config

APPLY_LOCK_PATH = "/run/awg-gw-apply.lock"   # замок обвязки: его держит core, тот же flock берёт скрипт


def uplink_applied_how(got: object) -> str:
    """unchanged | installed | refused | пусто — слово строки «uplink: …», как его отдала
    служба хоста (`Ran.how` итога `uplink_begin`); вывод заново не разбирается."""
    return str(getattr(got, "how", "") or "")


def uplink_conf_path(uplink_if: str) -> str:
    return f"{config.GW_CONF_DIR}/{uplink_if}.conf"
