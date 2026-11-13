"""dirfd.py — переименование внутри каталога, где пишет чужой владелец (`Host.rename`).

Правило то же, что у закладки (`Host.place`): путь к каталогу не разбирается по
имени — каталог открывается от корня по звену без следования ссылкам, а имена
внутри — относительно его дескриптора. Переименование само ссылок не проходит:
ссылка на месте имени переезжает как есть, её цель root не открывает и не трогает.
"""
from __future__ import annotations

import os

from awgbot.core.os.host import open_dir_nofollow


def rename_in(folder: str, name: str, to: str) -> bool:
    """`name` → `to` в каталоге `folder`; `name` нет — `False`. Звено-ссылка на пути к
    каталогу — `OSError` (ELOOP или ENOTDIR), каталога нет — `FileNotFoundError`."""
    for one in (name, to):
        if not one or "/" in one or one in (".", "..") or "\0" in one:
            raise ValueError(f"имя файла {one!r}: одно звено пути")
    dfd = open_dir_nofollow(folder)
    try:
        try:
            os.rename(name, to, src_dir_fd=dfd, dst_dir_fd=dfd)
        except FileNotFoundError:
            return False
        os.fsync(dfd)
    finally:
        os.close(dfd)
    return True
