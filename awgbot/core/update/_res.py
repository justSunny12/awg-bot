"""_res.py — временные юниты, файлы и каталоги, которые называет модуль update (владельцы —
`proto/owners.toml`)."""
from __future__ import annotations

from typing import Final

TMP_DIR: Final = "/tmp"                          # архив выпуска: установщик убирает его только отсюда
ARCHIVE_PREFIX: Final = "awg-bot-update-"        # имя файла архива — с этим началом и случайным хвостом
SIG_SUFFIX: Final = ".sig"                       # принятая подпись — `<архив>.sig`: там её ищет установщик
UNIT_APPLY: Final = "awg-bot-selfupdate"
UNIT_COMMIT: Final = "awg-bot-update-commit"     # и фиксация набора, и фиксация по отметке жизни
UNIT_REVERT: Final = "awg-bot-update-revert"
UNIT_RESTORE: Final = "awg-bot-restore"          # восстановление из резервной копии
BACKUPS: Final = "backups"                       # каталог резервных копий в каталоге данных агента
RUNNING: Final = "update-running"                # pid установщика под замком установки (пишет установщик)
