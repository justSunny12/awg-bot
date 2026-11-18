"""_res.py — файлы и юниты хоста, которые называет модуль host (владельцы — `proto/owners.toml`)."""
from __future__ import annotations

from typing import Final

# sshd и его владельцы
SSHD_CONFIG: Final = "/etc/ssh/sshd_config"
SSHD_DROPIN_DIR: Final = "/etc/ssh/sshd_config.d"
SOCKET_UNIT: Final = "ssh.socket"
SOCKET_DROPIN: Final = "/etc/systemd/system/ssh.socket.d/awg-bot.conf"
SERVICE_UNITS: Final = ("ssh.service", "sshd.service")      # Debian/Ubuntu, остальные
OMV_CONFIG: Final = "/etc/openmediavault/config.xml"

# другие хозяева правил файервола
UFW_CONF: Final = "/etc/ufw/ufw.conf"
FIREWALLD_UNIT: Final = "firewalld.service"

# чтения ядра для замеров и факта загрузки
BOOT_ID: Final = "/proc/sys/kernel/random/boot_id"
PROC_STAT: Final = "/proc/stat"
MEMINFO: Final = "/proc/meminfo"
MOUNTS: Final = "/proc/mounts"
UPTIME: Final = "/proc/uptime"
BOARD_MODEL: Final = "/proc/device-tree/model"
SOC_TEMP: Final = "/sys/class/thermal/thermal_zone0/temp"
THROTTLED: Final = "/sys/devices/platform/soc/soc:firmware/get_throttled"
DEV_BLOCK: Final = "/sys/dev/block"                          # номер устройства корня → имя (`/dev/root`)
MODULES: Final = "/lib/modules"
OSRELEASE: Final = "/proc/sys/kernel/osrelease"              # запущенное ядро (то же, что `uname -r`)

# поколение AmneziaWG хоста (пишут установщик и финал переезда профилей)
AWG_STATE: Final = "/etc/awg-bot/awg.state"

# уборка сборок модуля ядра: скрипт поставки и манифест рядом с ним
PRUNE_SCRIPT: Final = "awg-kernel-install.sh"
MANIFEST: Final = "awg.lock"
