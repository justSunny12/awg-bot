#!/usr/bin/env python3
"""
release_meta.py — метаданные релиза (awg-bot-release.json) для выпуска.

Инструмент выпуска (docs/RELEASING.md §2–§4), в поставку не идёт. Строит
метаданные из `awgbot/__version__.py`, `install/awg.lock` (поколение ядра) и
`awgbot/core/compat.py` (линия совместимости — поле `compat_floor`, она же
минимум выпуска — поле `requires`); проверяет их той же схемой, что читают
боты (awgbot/agent/updates/github/meta.py). Адресата у выпуска нет: каждый
выпуск — всему парку. Файл — docs/releases/vX.Y.Z[.P].json; его
build_release.sh кладёт вторым артефактом, выпуск загружает рядом с поставкой.

    python -m tools.release_meta --write
    python -m tools.release_meta --check docs/releases/v5.0.0.json --expect-version 5.0.0

Минимум равен COMPAT_FLOOR: ниже линии совместимости поставка не встаёт, и
минимум другой версии бот и терминал объяснили бы по-разному. --check читает
файл так же, как бот (предел 16 КБ, UTF-8, схема); с --expect-version сверяет
ещё версию сборки, поколение ядра с install/awg.lock и `compat_floor` с
COMPAT_FLOOR кода.

Минимум внутри линии не понижается: и запись, и --check с --expect-version
отказывают, если `requires` ниже, чем у предыдущего выпуска линии. Хост сверяет
минимум только самой цели: выпуск с меньшим минимумом провёл бы его мимо ступени,
которую назвал предыдущий. Предыдущий — старший ниже этой версии и не ниже
COMPAT_FLOOR из docs/CHANGELOG.md и docs/releases/; его минимум — из его файла.
Не узнать — отказ, а не «предыдущего нет».

Код 0 — успех; 1 — метаданные не прошли проверку (причина в stderr); 2 — неверные
аргументы.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _schema():
    """awgbot/agent/updates/github/meta.py — та же схема, что читают боты. Файлом, а
    не через пакет: пакет тянет конфиг (yaml), а сборке хватает python3."""
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "awg_release_meta_schema", ROOT / "awgbot" / "agent" / "updates" / "github" / "meta.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def installed_version(root: Path = ROOT) -> str:
    """Версия из awgbot/__version__.py — без импорта пакета."""
    text = (root / "awgbot" / "__version__.py").read_text(encoding="utf-8")
    m = re.search(r'^__version__\s*=\s*"([^"]+)"', text, re.M)
    if not m:
        raise SystemExit("в awgbot/__version__.py нет __version__")
    return m.group(1)


def awg_generation(root: Path = ROOT) -> int:
    """AWG_GENERATION из install/awg.lock."""
    text = (root / "install" / "awg.lock").read_text(encoding="utf-8")
    m = re.search(r"^AWG_GENERATION=(\d+)\s*$", text, re.M)
    if not m:
        raise SystemExit("в install/awg.lock нет AWG_GENERATION")
    return int(m.group(1))


def compat_floor() -> str:
    """COMPAT_FLOOR из awgbot/core/compat.py — той же строкой, что читает `compat_floor`
    в install/lib/updver.sh (пакет не импортируем: тянет конфиг)."""
    src = (ROOT / "awgbot" / "core" / "compat.py").read_text(encoding="utf-8")
    mt = re.search(r'^COMPAT_FLOOR\s*=\s*"(\d+\.\d+\.\d+)"', src, re.M)
    if not mt:
        raise ValueError("COMPAT_FLOOR не найден в awgbot/core/compat.py")
    return mt.group(1)


def build(version: str, gen: int) -> dict:
    """Метаданные выпуска (проверенные). Линия совместимости и минимум — из кода,
    из которого собирается выпуск."""
    m = _schema()
    floor = compat_floor()
    meta = {"schema": m.SCHEMA, "version": version, "awg_gen": gen, "compat_floor": floor, "requires": floor}
    return m.check(meta, version)


def _num(version: str) -> tuple[int, ...]:
    """Версия числами в четыре места: «5.0.0» и «5.0.0.0» — одно."""
    got = tuple(int(x) for x in version.split("."))
    return got + (0,) * (4 - len(got))


def released(root: Path) -> list[str]:
    """Версии выпусков дерева: записи журнала и файлы метаданных. Вместе: выпуск, у которого потерялось одно из двух,
    не должен выпасть молча — предыдущим стал бы тот, что перед ним."""
    try:
        journal = (root / "docs" / "CHANGELOG.md").read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        raise ValueError(f"предыдущий выпуск не узнать: docs/CHANGELOG.md не прочитан ({e})") from None
    got = set(re.findall(r"^## v(\d+\.\d+\.\d+(?:\.\d+)?)(?=\s|$)", journal, re.M))
    if not got:
        raise ValueError("предыдущий выпуск не узнать: в docs/CHANGELOG.md нет ни одной записи выпуска")
    for path in (root / "docs" / "releases").glob("v*.json"):
        if re.fullmatch(r"\d+\.\d+\.\d+(\.\d+)?", path.stem[1:]):
            got.add(path.stem[1:])
    return sorted(got, key=_num)


def previous(version: str, floor: str, root: Path) -> str | None:
    """Предыдущий выпуск линии; `None` — его нет: версия — сама линия, её хотфикс без выпусков до него либо ниже
    линии. Версия дальше, а выпусков линии до неё не видно, — отказ: они были, дерево их не знает."""
    if _num(version) <= _num(floor):
        return None
    line = [v for v in released(root) if _num(floor) <= _num(v) < _num(version)]
    if line:
        return line[-1]
    if _num(version)[:3] == _num(floor)[:3]:
        return None
    raise ValueError(f"предыдущий выпуск не узнать: ни в docs/CHANGELOG.md, ни в docs/releases нет выпуска линии "
                     f"{floor} ниже {version}")


def check_minimum(meta: dict, root: Path) -> None:
    """Минимум выпуска — не ниже минимума предыдущего выпуска линии."""
    m = _schema()
    prev = previous(meta["version"], meta["compat_floor"], root)
    if prev is None:
        return
    path = root / "docs" / "releases" / f"v{prev}.json"
    try:
        was = m.parse(path.read_bytes(), path.stem)["requires"]
    except (OSError, m.MetaError) as e:
        raise ValueError(f"минимум предыдущего выпуска v{prev} не узнать: docs/releases/v{prev}.json — {e}") from None
    if _num(meta["requires"]) < _num(was):
        raise ValueError(f"минимум {meta['requires']} ниже, чем у предыдущего выпуска v{prev} ({was}): хост ниже {was} "
                         f"прошёл бы мимо этой ступени")


def dump(meta: dict) -> str:
    return json.dumps(meta, ensure_ascii=False, indent=2) + "\n"


def main(argv: list[str]) -> int:
    m = _schema()
    ap = argparse.ArgumentParser(prog="release_meta", description="метаданные релиза")
    ap.add_argument("--version", help="версия релиза (по умолчанию — awgbot/__version__.py)")
    ap.add_argument("--write", action="store_true", help="записать docs/releases/vВЕРСИЯ.json")
    ap.add_argument("--check", metavar="FILE", help="проверить готовый файл")
    ap.add_argument("--expect-version",
                    help="с --check: версия обязана совпасть, поколение — с install/awg.lock, минимум — "
                         "не ниже предыдущего выпуска линии")
    try:
        args = ap.parse_args(argv[1:])
    except SystemExit:
        return 2
    try:
        if args.check:
            path = Path(args.check)
            meta = m.parse(path.read_bytes(), path.stem)  # как читает бот: предел, UTF-8, схема
            if args.expect_version:
                if meta["version"] != args.expect_version:
                    raise m.MetaError(f"версия {meta['version']}, а собирается {args.expect_version}")
                gen = awg_generation()
                if meta["awg_gen"] != gen:
                    raise m.MetaError(f"поколение ядра {meta['awg_gen']}, а в install/awg.lock — {gen}")
                if meta["compat_floor"] != compat_floor():
                    raise m.MetaError(f"линия совместимости {meta['compat_floor']!r}, а в awgbot/core/compat.py — "
                                      f"{compat_floor()}")
                check_minimum(meta, ROOT)
            return 0
        version = args.version or installed_version()
        meta = build(version, awg_generation())
        check_minimum(meta, ROOT)
    except (m.MetaError, ValueError, OSError) as e:
        print(f"метаданные релиза: {e}", file=sys.stderr)
        return 1
    if args.write:
        out = ROOT / "docs" / "releases" / f"v{version}.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(dump(meta), encoding="utf-8")
        print(out)
    else:
        sys.stdout.write(dump(meta))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
