"""filekind.py — какой файл прислали в чат бота шлюза: по имени и по началу.

Конфигурацию шлюз получает только документом по каналу, своих резервных копий у шлюза нет. Поэтому из файлов чата
серверу уходит только резервная копия сервера AWG (вторая точка входа восстановления; вопрос — в чате бота сервера);
прочее — «не наш файл» (бот молчит). Крупнее предела передачи (`wire.gwchan.relay.MAX_BYTES`) — «большой», если
по имени это резервная копия, иначе «не наш».

Резервная копия — по имени (`awg-bot-backup…` с расширением из `SUFFIXES`) либо по заголовку шифрованной копии.
Открытый архив с таким именем тоже уходит серверу: что он не зашифрован, говорит сервер.
"""
from __future__ import annotations

from typing import Final

SUFFIXES: Final = (".tgz", ".tgz.enc", ".tar.gz", ".tar.gz.enc")
COPY_MAGIC: Final = b"AWGBK1"                    # шифрованная резервная копия awg-bot


def by_name(name: str) -> bool:
    """Резервная копия ли это по имени."""
    n = (name or "").lower()
    return n.endswith(SUFFIXES) and n.startswith("awg-bot-backup")


def by_content(named: bool, blob: bytes) -> bool:
    """Резервная копия ли это по содержимому (имя — запасом)."""
    return named or blob.startswith(COPY_MAGIC)


__all__ = ["COPY_MAGIC", "SUFFIXES", "by_content", "by_name"]
