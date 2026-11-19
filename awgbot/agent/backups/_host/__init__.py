"""_host — сторона хоста модуля backups: файлы хоста с ключами для копии и запуск восстановления.

- `export` — выгрузка набора `backup` службой хоста (`files.export`): `tar` с файлами, каждый под тем
  именем, каким он лежит в копии (`awg/<интерфейс>.conf`, `root/gw-<линк>.conf`, файлы каталога части
  бота). Файл есть, а не прочитан, — отказ всей выгрузки (`failed{why: read, path}`): копия без него
  выглядела бы полной;
- `restore` — запуск восстановления установленным кодом (`update.restore`): службы останавливает и
  запускает сценарий восстановления вне процесса агента, итог он оставляет маркерами.

Отказ службы хоста — `kernel.host.HostRefused` как есть: что из него следует, решает тело. Снимок своей
базы агент снимает сам (`Kernel.copy_to`), следы интерфейса бота везёт модуль канала. Исполнение —
`core.Core` над клиентом службы хоста.
"""
from __future__ import annotations

from typing import Protocol, Sequence

from awgbot.proto.types import Fd


class Host(Protocol):
    def export(self, main: str, links: Sequence[str], pair: str | None) -> Fd:
        """Выгрузка набора `backup`: конфиг интерфейса сервера `main`, обе стороны каждого линка из
        `links`, линк пары `pair` (`None` — пары нет), файлы части бота. Дескриптор на чтение — `tar`."""
        ...

    def restore(self, copy: str) -> None:
        """Запустить восстановление из файла `copy` (каталог копий, прямо в нём): ответ — когда юнит
        поставлен; отказ (`denied{why: copy | installing}`, `failed`) — `HostRefused`."""


__all__ = ["Host"]
