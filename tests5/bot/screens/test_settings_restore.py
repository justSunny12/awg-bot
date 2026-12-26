"""Восстановление из присланной копии — расхождение эталонов с 4.2.0.

Сценарии вопроса, запуска, отмены и отказов на файл ждут стенда, который умеет прислать боту файл и скачать его
(`getFile` подставного чата) и снять настоящую шифрованную копию (выгрузка набора копии у службы хоста стенда): до тех
пор их эталоны ждут в `pending/admin/backups.txt`, а поведение держит `tests5/bot/settings/test_restore.py`.

Цена ошибки: экран, которого в 5.0.0 нет, числится ждущим и однажды получил бы сценарий под чужое поведение.
"""
from __future__ import annotations

SHOTS: tuple = ()
# восстановление выпуск не меняет (копия с выпуска новее — отказ «сначала обнови»): ни скачивания выпуска с GitHub,
# ни сверки его sha256, ни предупреждения о снятом выпуске; копий шлюза прежних версий у 5.0.0 нет — копия одна, сервера
REMOVED = {
    "adm.restore.gw",
    "adm.restore.release.digest", "adm.restore.release.down", "adm.restore.release.fetch", "adm.restore.release.github",
    "adm.restore.release.none", "adm.restore.release.up", "adm.restore.release.withdrawn", "adm.restore.release.yes",
}
