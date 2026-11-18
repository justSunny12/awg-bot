"""nftread.py — чтение объекта nftables: «объекта нет» отдельно от «не прочитать».

`nft list …` отвечает кодом 1 и тогда, когда таблицы, набора или цепочки нет, и тогда,
когда ядро отказало по существу (нет прав, модуль не загружен, ошибка разбора). По коду их
не различить, а смешать нельзя: «не прочитать» — не «нет» (иначе сверка ставила бы таблицу
как впервые, а чтение показывало бы «правила нет» на стоящем правиле). Отсутствие объекта
nft называет словами errno `ENOENT`; язык вывода закреплён запуском (`LANG=C`), так что
слова устойчивы. Прочие отказы — общей формой хоста `failed{why: exit}`.
"""
from __future__ import annotations

from typing import Final, Sequence

from awgbot.core.os.host import Done, Host, exit_failed

ABSENT: Final = 1                                  # код nft и у «объекта нет», и у отказа по существу
_NO_OBJECT: Final = "No such file or directory"    # strerror(ENOENT): таблицы, набора или цепочки нет


def absent(done: Done) -> bool:
    """Ответ nft — «объекта нет», а не отказ."""
    return done.code == ABSENT and _NO_OBJECT in done.err


def listed(host: Host, args: Sequence[str], *, timeout: float) -> Done | None:
    """`nft <args>` (чтение): ответ программы; объекта нет — `None`; иной отказ — `failed{why: exit}`."""
    done = host.run(["nft", *args], timeout=timeout, ok=(0, ABSENT))
    if done.code == 0:
        return done
    if absent(done):
        return None
    raise exit_failed("nft", done)


__all__ = ["ABSENT", "absent", "listed"]
