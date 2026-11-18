"""eventsgen.py — `awgbot/proto/events.py` из каталога событий `events.toml`.

Источник имён и вариантов — файл каталога; модуль констант — его производное
для импортёров, которым нужны только имена (место выпуска, тесты, помощник
`tests/eventkit.py`): опечатка в имени падает при импорте, а не теряется в
строке. Руками модуль не правят — сторож сверяет его текст с выводом
генератора, и расхождение красное.

    python -m tests.eventsgen           # переписать events.py
    python -m tests.eventsgen --check   # код возврата 1, если файл не вывод генератора

Генератор каталог не проверяет — это делает загрузчик (`events_load.py`) и
сторожа: здесь только то, без чего модуль не собрать (таблица записи, имя —
идентификатор Python, область события из перечня, варианты — строки). Сигналы
(`sig_*`) — константами после событий, тем же порядком областей (область
сигнала вне перечня — в конце, по имени); вариантов у них нет, в `CATALOG` они
не входят. Загрузчик сам берёт перечень областей из `events.py`, поэтому
генератор от загрузчика не зависит: иначе новую область нельзя было бы завести — загрузчик отказал бы
записи раньше, чем генератор впишет её область.

Перечень областей живёт здесь, а не в каталоге: у области бывает ноль записей
(`lan` — события локальной сети ещё не названы), а таблица каталога — всегда
запись события.
"""
from __future__ import annotations

import argparse
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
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
    "lan",
    "dns",
    "softwareUpdate",
    "backup",
    "migration",
    "reservePair",
    "reserveSwitch",
    "reserveQuorum",
    "reserveJournal",
    "channel",
    "health",
    "service",
    "upgrade42",
)

WIDTH = 80                       # ширина строки-раздела «# ── область ───…»

HEAD = '''"""events.py — имена событий: что случилось, одним написанием везде.

Событие называют парой из закрытых списков: имя (`evt_<область>_<объект>_<факт>`)
и вариант — уточнение из перечня этого имени (у события без вариантов — пусто).
В журнале и тестах пара пишется через точку: `evt_gateway_update_failed.final`.
Имя — константа с тем же написанием: опечатка в месте выпуска падает при
импорте, а не теряется в строке.

Текста здесь нет: слова для человека рисует тот, кто событие показывает.

Файл — вывод генератора из каталога `events.toml` (`python -m tests.eventsgen`):
имя и варианты заводятся записью каталога, руками модуль не правят.

Договорная часть файла — перечень областей `AREAS` (первый сегмент имени после
`evt_`; в этом порядке идут области каталога) и подписи `problem`, `name`. Константы
имён (`evt_*`, `sig_*`) и таблица `CATALOG` «имя → варианты» — вывод генератора
из записей каталога, в договор отдельно не выписываются: их держит каталог.
"""
from __future__ import annotations

from typing import Final, Mapping

'''

TAIL = '''

def problem(kind: str, variant: str = "") -> str | None:
    """Чем пара не из каталога: `kind` — имени события нет, `variant` — у имени нет такого
    варианта; `None` — пара из каталога. Сигнал (`sig_*`) парой события не называется — для
    него `kind`: его имя — константа этого файла, проверка выпуска — у очереди событий."""
    variants = CATALOG.get(kind)
    if variants is None:
        return "kind"
    if variant and variant not in variants:
        return "variant"
    return None


def name(kind: str, variant: str = "") -> str:
    """Запись пары для журнала и тестов: `kind` или `kind.variant`."""
    return f"{kind}.{variant}" if variant else kind


__all__ = ["AREAS", "CATALOG", "name", "problem"]
'''


class GenError(ValueError):
    """Каталог нельзя превратить в модуль констант; в тексте — имя записи."""


def records(text: str) -> list[tuple[str, tuple[str, ...]]]:
    """(имя, варианты) по порядку файла: события и сигналы."""
    try:
        raw = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise GenError(f"каталог событий не разобран: {e}") from None
    out: list[tuple[str, tuple[str, ...]]] = []
    for kind, body in raw.items():
        if not isinstance(body, dict):
            raise GenError(f"{kind}: запись — не таблица")
        if not kind.startswith(("evt_", "sig_")) or not kind.isidentifier() or len(kind.split("_")) < 3:
            raise GenError(f"{kind}: имя не годится в константу")
        if kind.startswith("evt_") and kind.split("_")[1] not in AREAS:
            raise GenError(f"{kind}: области {kind.split('_')[1]!r} нет в перечне генератора")
        variants = body.get("variants", [])
        if not isinstance(variants, list) or not all(isinstance(v, str) for v in variants):
            raise GenError(f"{kind}: variants — не перечень строк")
        out.append((kind, tuple(variants)))
    return out


def _rule(area: str) -> str:
    head = f"# ── {area} "
    return head + "─" * max(2, WIDTH - len(head))


def _variants(variants: tuple[str, ...]) -> str:
    if not variants:
        return "()"
    if len(variants) == 1:
        return f'("{variants[0]}",)'
    return "(" + ", ".join(f'"{v}"' for v in variants) + ")"


def render(text: str) -> str:
    """Текст `events.py` по тексту каталога. Константы событий — разделами областей в
    порядке перечня областей, внутри раздела — в порядке файла; затем сигналы тем же
    порядком; затем перечень «имя события → варианты»."""
    by_area: dict[str, list[tuple[str, tuple[str, ...]]]] = {area: [] for area in AREAS}
    sig_area: dict[str, list[str]] = {}
    for kind, variants in records(text):
        if kind.startswith("sig_"):
            sig_area.setdefault(kind.split("_")[1], []).append(kind)
            continue
        by_area[kind.split("_")[1]].append((kind, variants))
    lines = ["# области — первый сегмент имени после `evt_`; `upgrade42` — события переходного пакета 5.0.0",
             "# (владелец записей — часть `upgrade42`; следующий выпуск снимает область вместе с пакетом)",
             "AREAS: Final[tuple[str, ...]] = ("]
    lines += [f'    "{area}",' for area in AREAS]
    lines.append(")")
    ordered: list[tuple[str, tuple[str, ...]]] = []
    for area in AREAS:
        if not by_area[area]:
            continue
        lines += ["", _rule(area)]
        lines += [f'{kind}: Final = "{kind}"' for kind, _ in by_area[area]]
        ordered += by_area[area]
    sig_order = [a for a in AREAS if a in sig_area] + sorted(a for a in sig_area if a not in AREAS)
    for area in sig_order:
        lines += ["", _rule(f"сигналы: {area}")]
        lines += [f'{name}: Final = "{name}"' for name in sig_area[area]]
    lines += ["", "# имя события → его варианты (пусто — вариантов нет); сигналов здесь нет",
              "CATALOG: Final[Mapping[str, tuple[str, ...]]] = {"]
    lines += [f"    {kind}: {_variants(variants)}," for kind, variants in ordered]
    lines.append("}")
    return HEAD + "\n".join(lines) + "\n" + TAIL


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m tests.eventsgen",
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
            print(f"eventsgen: {args.out} — не вывод генератора: python -m tests.eventsgen", file=sys.stderr)
            return 1
        return 0
    if have != want:
        args.out.write_text(want, encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
