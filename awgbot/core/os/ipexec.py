"""ipexec.py — программа, которую запустит сама `ip`.

`ip` из перечня программ запускает программы сама: `ip netns exec <пространство>
<программа> …` (и `ip -all netns exec <программа>` — во всех пространствах), а
`ip -batch` — команды из файла. Хост сверяет и эту программу с перечнем
(`host.program_of`): иначе `ip` была бы оболочкой для чего угодно. Слова `ip`
понимает и началами («netn», «e»), ключи — и с двумя чертами.
"""
from __future__ import annotations

from typing import Final, Sequence

# ключи `ip` со значением (значение — следующим словом) и сколько знаков начала узнаёт `ip`
_VALUED: Final = (("-netns", 2), ("-loops", 2), ("-family", 2), ("-rcvbuf", 3))


def _word(arg: str, word: str, least: int) -> bool:
    return len(arg) >= least and word.startswith(arg)


def netns_inner(argv: Sequence[str]) -> int | None:
    """Где в команде `ip` начинается программа, которую она запустит в пространстве
    (`ip netns exec`); команда без такой программы — `None`. Пакетный режим и `netns
    exec` без программы — ошибка вызывающего кода (`ValueError`): что запустится, не
    сверить."""
    i, every = 1, False
    while i < len(argv) and argv[i].startswith("-"):
        opt = argv[i][1:] if argv[i].startswith("--") else argv[i]
        if _word(opt, "-batch", 2):
            raise ValueError("ip -batch: команды из файла не сверить с перечнем программ")
        if _word(opt, "-all", 2):
            every = True
        i += 2 if any(_word(opt, v, least) for v, least in _VALUED) else 1
    if i + 1 >= len(argv) or not (_word(argv[i], "netns", 3) and _word(argv[i + 1], "exec", 1)):
        return None
    at = i + 2 + (0 if every else 1)
    if at >= len(argv):
        raise ValueError("ip netns exec без программы")
    return at
