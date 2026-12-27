"""notify.py — слова «🔔 Уведомления»: тихие часы и пороги алертов хоста вложенными строками под своими тумблерами."""
from __future__ import annotations

from typing import Final

from awgbot.render.textfmt.rich import NEST

QUIET: Final = "Тихие часы"
START: Final = f"{NEST}начало"
END: Final = f"{NEST}конец"
ALERTS: Final = "Алерты хоста"
CPU: Final = f"{NEST}CPU"
TEMP: Final = f"{NEST}Температура (шлюз)"     # порог один на все шлюзы; тумблер — общий с остальными
RAM: Final = f"{NEST}RAM"
DISK: Final = f"{NEST}диск"
OPEN: Final = "открыть"

START_ASK: Final = "Начало тихих часов"
END_ASK: Final = "Конец тихих часов"
CPU_ASK: Final = "Порог CPU"
RAM_ASK: Final = "Порог RAM"
DISK_ASK: Final = "Порог диска"
TEMP_ASK: Final = "Порог температуры шлюза"
PCT: Final = "%"
CELSIUS: Final = " °C"

NOTE: Final = ("В тихие часы уведомления приходят без звука, кроме аварий.\n"
               "Аварии на e-mail — только когда Telegram недоступен: простой AWG, сбой шлюза, перегрузка сервера")

__all__ = ["ALERTS", "CELSIUS", "CPU", "CPU_ASK", "DISK", "DISK_ASK", "END", "END_ASK", "NOTE", "OPEN", "PCT", "QUIET",
           "RAM", "RAM_ASK", "START", "START_ASK", "TEMP", "TEMP_ASK"]
