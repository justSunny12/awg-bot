"""_res.py — временные юниты, файлы и каталоги, которые называет модуль update (владельцы —
`proto/owners.toml`)."""
from __future__ import annotations

from typing import Final

TMP_DIR: Final = "/tmp"                          # архив выпуска: установщик убирает его только отсюда
# архив и подпись — в своём каталоге (0700, случайное имя с этим началом) под `TMP_DIR`: имена внутри
# никому, кроме root, не видны и не заняты заранее
WORK_PREFIX: Final = "awg-core-update-"
ARCHIVE_PREFIX: Final = "awg-bot-update-"        # имя файла архива — с этим началом и случайным хвостом
SIG_SUFFIX: Final = ".sig"                       # принятая подпись — `<архив>.sig`: там её ищет установщик
RESTORE_PREFIX: Final = "awg-core-restore-"      # копия файла восстановления — в своём каталоге под `TMP_DIR`
# копия из чата и план из вопроса рядом с ней: сценарий восстановления узнаёт копию из чата по имени и
# берёт план рядом с ней, а по окончании убирает обе
PENDING: Final = "restore-pending.tgz.enc"
PENDING_PLAN: Final = "restore-pending.plan.json"
UNIT_APPLY: Final = "awg-bot-selfupdate"
UNIT_COMMIT: Final = "awg-bot-update-commit"     # и фиксация набора, и фиксация по отметке жизни
UNIT_REVERT: Final = "awg-bot-update-revert"
UNIT_RESTORE: Final = "awg-bot-restore"          # восстановление из резервной копии
BACKUPS: Final = "backups"                       # каталог резервных копий в каталоге данных агента
RUNNING: Final = "update-running"                # pid установщика под замком установки (пишет установщик в каталог состояния службы хоста)
# замок заданий: `flock` держит служба хоста, пока идёт хоть одно её задание; установщик только пробует его
# (`flock -n`) — то же имя в одной переменной `awg-bot.sh`. Лежит рядом с отметкой установщика, 0600
JOBS_LOCK: Final = "jobs.lock"
