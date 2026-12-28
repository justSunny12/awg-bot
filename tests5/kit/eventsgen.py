"""eventsgen.py — `awgbot/proto/events.py` из каталога событий `events.toml`.

Источник имён — файл каталога; модуль констант — его производное
для импортёров, которым нужны только имена (место выпуска, тесты, помощник
`tests5/kit/events.py`): опечатка в имени падает при импорте, а не теряется в
строке. Руками модуль не правят — сторож сверяет его текст с выводом
генератора, и расхождение красное.

    python -m tests5.kit.eventsgen           # переписать events.py
    python -m tests5.kit.eventsgen --check   # код возврата 1, если файл не вывод генератора

Генератор каталог не проверяет — это делает загрузчик (`events_load.py`) и
сторожа: здесь только то, без чего модуль не собрать (таблица записи, имя —
идентификатор Python, область события из перечня). Сигналы (`sig_*`) —
константами после событий, тем же порядком областей (область сигнала вне
перечня — в конце, по имени). Загрузчик сам берёт перечень областей из `events.py`, поэтому
генератор от загрузчика не зависит: иначе новую область нельзя было бы завести — загрузчик отказал бы
записи раньше, чем генератор впишет её область.

Перечень областей живёт здесь, а не в каталоге: он задаёт порядок разделов
модуля, а таблица каталога — всегда запись события.
"""
from __future__ import annotations

import argparse
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TOML = ROOT / "awgbot" / "proto" / "events.toml"
OUT = ROOT / "awgbot" / "proto" / "events.py"

# области — первый сегмент имени после `evt_`; порядок — порядок разделов модуля
AREAS = (
    "subscription",
    "traffic",
    "profile",
    "device",
    "interface",
    "firewall",
    "gateway",
    "regionalRouting",
    "dns",
    "softwareUpdate",
    "backup",
    "migration",
    "health",
    "service",
)

WIDTH = 80                       # ширина строки-раздела «# ── область ───…»

HEAD = '''"""events.py — имена событий: что случилось, одним написанием везде.

Событие называют парой из закрытых списков: имя (`evt_<область>_<объект>_<факт>`)
и вариант — уточнение из перечня этого имени (у события без вариантов — пусто).
В журнале и тестах пара пишется через точку: `evt_gateway_revert_failed.back`.
Имя — константа с тем же написанием: опечатка в месте выпуска падает при
импорте, а не теряется в строке.

Текста здесь нет: слова для человека рисует тот, кто событие показывает.

Файл — вывод генератора из каталога `events.toml` (`python -m tests5.kit.eventsgen`):
имя заводится записью каталога, руками модуль не правят. Варианты имени и пару с ним
сверяет загрузчик каталога (`events_load`), здесь их нет.

Договорная часть файла — перечень областей `AREAS` (первый сегмент имени после
`evt_`; в этом порядке идут области каталога). Константы имён (`evt_*`, `sig_*`) —
вывод генератора из записей каталога, в договор отдельно не выписываются: их держит
каталог.
"""
from __future__ import annotations

from typing import Final

'''

TAIL = '''

__all__ = ["AREAS"]
'''


class GenError(ValueError):
    """Каталог нельзя превратить в модуль констант; в тексте — имя записи."""


def records(text: str) -> list[str]:
    """Имена по порядку файла: события и сигналы."""
    try:
        raw = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise GenError(f"каталог событий не разобран: {e}") from None
    out: list[str] = []
    for kind, body in raw.items():
        if not isinstance(body, dict):
            raise GenError(f"{kind}: запись — не таблица")
        if not kind.startswith(("evt_", "sig_")) or not kind.isidentifier() or len(kind.split("_")) < 3:
            raise GenError(f"{kind}: имя не годится в константу")
        if kind.startswith("evt_") and kind.split("_")[1] not in AREAS:
            raise GenError(f"{kind}: области {kind.split('_')[1]!r} нет в перечне генератора")
        out.append(kind)
    return out


def _rule(area: str) -> str:
    head = f"# ── {area} "
    return head + "─" * max(2, WIDTH - len(head))


def render(text: str) -> str:
    """Текст `events.py` по тексту каталога. Константы событий — разделами областей в
    порядке перечня областей, внутри раздела — в порядке файла; затем сигналы тем же
    порядком."""
    by_area: dict[str, list[str]] = {area: [] for area in AREAS}
    sig_area: dict[str, list[str]] = {}
    for kind in records(text):
        if kind.startswith("sig_"):
            sig_area.setdefault(kind.split("_")[1], []).append(kind)
            continue
        by_area[kind.split("_")[1]].append(kind)
    lines = ["# области — первый сегмент имени после `evt_`",
             "AREAS: Final[tuple[str, ...]] = ("]
    lines += [f'    "{area}",' for area in AREAS]
    lines.append(")")
    for area in AREAS:
        if not by_area[area]:
            continue
        lines += ["", _rule(area)]
        lines += [f'{kind}: Final = "{kind}"' for kind in by_area[area]]
    sig_order = [a for a in AREAS if a in sig_area] + sorted(a for a in sig_area if a not in AREAS)
    for area in sig_order:
        lines += ["", _rule(f"сигналы: {area}")]
        lines += [f'{name}: Final = "{name}"' for name in sig_area[area]]
    return HEAD + "\n".join(lines) + "\n" + TAIL


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m tests5.kit.eventsgen",
                                     description=(__doc__ or "").split("\n", 1)[0])
    parser.add_argument("--check", action="store_true", help="не писать, а сверить: 1 — файл не вывод генератора")
    parser.add_argument("--toml", type=Path, default=TOML, help=argparse.SUPPRESS)
    parser.add_argument("--out", type=Path, default=OUT, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    try:
        want = render(args.toml.read_text(encoding="utf-8"))
    except GenError as e:
        print(f"eventsgen: {e}", file=sys.stderr)
        return 2
    have = args.out.read_text(encoding="utf-8") if args.out.is_file() else ""
    if args.check:
        if have != want:
            print(f"eventsgen: {args.out} — не вывод генератора: python -m tests5.kit.eventsgen", file=sys.stderr)
            return 1
        return 0
    if have != want:
        args.out.write_text(want, encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
