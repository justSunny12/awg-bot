"""`python -m awgbot.upgrade42` — вход части установщика (root). Только передаёт управление `cli.main`;
импортов сверх `cli` на верхнем уровне нет (команды под окружением 4.2.0 не должны тянуть зависимости 5.0.0)."""
from __future__ import annotations

import sys

from awgbot.upgrade42.cli import main

if __name__ == "__main__":
    sys.exit(main())
