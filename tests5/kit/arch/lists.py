"""Закрытые перечни «только вниз»: места «файл:строка что», сверка с перечнем."""
from __future__ import annotations

import typing
from pathlib import Path
from typing import NamedTuple

# корень — атрибутом пакета, а не своим именем: проба сторожа подменяет `tests5.kit.arch.ROOT`
import tests5.kit.arch as _arch

from .paths import data_lines


# ── закрытые перечни «только вниз» ──────────────────────────────────────────
# Сторож сверяет найденное в дереве продукта с закрытым перечнем (и его потолком).
# Обе стороны закрыты: мест стало больше — новое нарушение; меньше — строка снимается
# и потолок опускается тем же коммитом, иначе запас молча съест следующая правка.

class Place(NamedTuple):
    file: str                 # путь от корня репозитория
    line: int
    what: str

    def __str__(self) -> str:
        return f"{self.file}:{self.line} {self.what}"

def closed_list_problems(found: typing.Iterable[str], path: Path, ceiling: int) -> tuple[str, str]:
    """(что выросло, что можно снять) — найденное против закрытого перечня `path` и его
    потолка: новой строки в коде нет в перечне или перечень длиннее потолка — выросло;
    строка перечня больше не находится или потолок выше перечня — снять и опустить."""
    listed = data_lines(path)
    got, name = set(found), path.relative_to(_arch.ROOT).as_posix()
    grown = [f"  нет в перечне {name}: {x}" for x in sorted(got - set(listed))]
    if len(listed) > ceiling or len(set(listed)) != len(listed):
        grown.append(f"  перечень {name} — {len(listed)} строк при потолке {ceiling}: он только убывает и без повторов")
    gone = [f"  больше не находится — сними строку из {name}: {x}" for x in sorted(set(listed) - got)]
    if len(listed) < ceiling:
        gone.append(f"  строк в {name} стало меньше — опусти потолок до {len(listed)} (записано {ceiling})")
    return "\n".join(grown), "\n".join(gone)

def counted_list_problems(places: list[Place], path: Path) -> tuple[str, str]:
    """(что выросло, что можно опустить) — счёт мест по файлам против перечня `path` со
    строками «файл число». Файла нет в перечне — его потолок ноль; файл перечня без мест —
    строка снимается."""
    name = path.relative_to(_arch.ROOT).as_posix()
    was: dict[str, int] = {}
    grown: list[str] = []
    for ln in data_lines(path):
        f, _, n = ln.rpartition(" ")
        if f in was or not n.isdigit() or n == "0":
            grown.append(f"  строка перечня {name} не по форме «файл число» или повторяет файл: {ln}")
        was[f] = int(n) if n.isdigit() else 0
    now: dict[str, list[int]] = {}
    for p in places:
        now.setdefault(p.file, []).append(p.line)
    grown += [f"  {f}: стало {len(ls)} при потолке {was.get(f, 0)} — новое место среди строк "
              f"{', '.join(map(str, sorted(ls)))}" for f, ls in sorted(now.items()) if len(ls) > was.get(f, 0)]
    slack = [(f"  {f}: стало меньше — опусти потолок до {len(now[f])} (записано {n}) в {name}" if f in now
              else f"  {f}: больше не находится — сними строку из {name}")
             for f, n in sorted(was.items()) if len(now.get(f, ())) < n]
    return "\n".join(grown), "\n".join(slack)
