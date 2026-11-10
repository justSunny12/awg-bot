"""corewords.py — отказ core словами для человека: одно начало строки у всех фасадов.

Отдельно от `coreclient`: здесь только текст, к core отсюда никто не ходит —
слова нужны и там, где до клиента дело не дошло (гостевой экземпляр, подставной
исполнитель).

Часть называется «служба хоста»: до чата и терминала имя `core` не доходит.
`busy` — «занята» с причиной в скобках (соединения, исполнитель, задание,
замок): действие не исполнено, повтор имеет смысл. Ошибка ОС (`os` в данных
отказа) — словом errno третьим в скобках; иной текст на этом месте (ошибка
сокета — с путём) не пересказывается. Подробности (программа, хвост вывода)
дописывает фасад.
"""
from __future__ import annotations

import re
from typing import Final

_ERRNO: Final = re.compile(r"E[A-Z0-9]{2,15}")


def refusal(what: str, e: Exception) -> str:
    """«<что>: служба хоста отказала (имя, причина, errno)» или «…занята (причина)»."""
    name = str(getattr(e, "name", "") or type(e).__name__)
    why = (getattr(e, "data", None) or {}).get("why")
    if name == "busy":
        return f"{what}: служба хоста занята" + (f" ({why})" if why else "")
    words = [name, str(why or ""), os_word(e)]
    return f"{what}: служба хоста отказала ({', '.join(w for w in words if w)})"


def os_word(e: Exception) -> str:
    """Слово errno из данных отказа core (`ENOSPC`) или пусто."""
    word = (getattr(e, "data", None) or {}).get("os")
    return word if isinstance(word, str) and _ERRNO.fullmatch(word) else ""
