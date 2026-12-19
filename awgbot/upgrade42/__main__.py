"""python -m awgbot.upgrade42 — вход программы переноса; зовёт установщик, от root.

    inspect --facts КАТАЛОГ [--built ОКРУЖЕНИЕ]   можно ли начинать; --built — второй допуск, 4.2.x остановлена
    move --out КАТАЛОГ                            собрать базу и файлы 5.0.0 рядом
    verify --out КАТАЛОГ [--placed]               сверить собранное с 4.2.0; --placed — то, что уже на местах 5.0.0

Ответ — строками «ИМЯ=значение» в stdout, слова к ним говорит установщик. Код 0 — да: `ROLE`, `AWG_DIR`, `WARN` (по строке
на предупреждение: «код имена»). Код 3 — отказ: `REFUSE` (код), `WHAT` (что мешает, по строке на имя, не больше пяти),
`HIDDEN` (сколько имён не названо), `MORE` (сколько причин ещё). Код 1 — ошибка программы: место в коде, без текста исключения —
в нём бывают значения.
"""
from __future__ import annotations

import argparse
import sys
import traceback
from pathlib import Path
from typing import Final, Sequence

from . import admission
from . import site as place
from .admission.frame import Refusal, name
from .errors import MoveError, SourceError
from .move.run import run
from .source.files import Tree
from .verify import placed, verify

REFUSED: Final = 3
NAMED: Final = 5


def _say(word: str, value: object) -> None:
    print(f"{word}={value}")


def _refuse(found: tuple[Refusal, ...]) -> int:
    first = found[0]
    _say("REFUSE", first.code)
    for what in first.what[:NAMED]:
        _say("WHAT", what)
    _say("HIDDEN", max(0, len(first.what) - NAMED))
    _say("MORE", len(found) - 1)
    return REFUSED


def _inspect(root: Path, facts: str, built: str) -> int:
    verdict, site = admission.inspect(root, facts, built)
    if verdict.refusals or site is None:
        return _refuse(verdict.refusals)
    _say("ROLE", site.role)
    _say("AWG_DIR", site.awg_dir)
    for code, names in verdict.warned:
        _say("WARN", " ".join((code, *names)))
    return 0


def _move(root: Path, out: Path) -> int:
    """Допуск уже дан: здесь роль и настройки только читаются заново."""
    tree = Tree(root)
    try:
        conf = place.conf(tree)
        role = place.role(conf)
        if role is None:
            return _refuse((Refusal("role"),))
        run(place.site(root, tree, conf, role), out)
    except (SourceError, MoveError) as e:
        return _refuse((Refusal("read" if isinstance(e, SourceError) else "move", (name(str(e)),)),))
    return 0


def _verify(root: Path, out: Path, on_place: bool) -> int:
    try:
        if on_place:
            found = placed(root, out)
        else:
            tree = Tree(root)
            conf = place.conf(tree)
            role = place.role(conf)
            if role is None:
                return _refuse((Refusal("role"),))
            found = verify(place.site(root, tree, conf, role), out)
    except SourceError as e:
        return _refuse((Refusal("read", (name(str(e)),)),))
    return _refuse((Refusal("verify", tuple(name(str(d)) for d in found)),)) if found else 0


def main(argv: Sequence[str] | None = None) -> int:
    args = argparse.ArgumentParser(prog="awgbot.upgrade42", allow_abbrev=False)
    args.add_argument("--root", type=Path, default=Path("/"))
    does = args.add_subparsers(dest="does", required=True)
    asked = does.add_parser("inspect", allow_abbrev=False)
    asked.add_argument("--facts", required=True)
    asked.add_argument("--built", default="")
    does.add_parser("move", allow_abbrev=False).add_argument("--out", type=Path, required=True)
    checked = does.add_parser("verify", allow_abbrev=False)
    checked.add_argument("--out", type=Path, required=True)
    checked.add_argument("--placed", action="store_true")
    got = args.parse_args(argv)
    try:
        if got.does == "inspect":
            return _inspect(got.root, got.facts, got.built)
        return _move(got.root, got.out) if got.does == "move" else _verify(got.root, got.out, got.placed)
    except Exception as e:                                # noqa: BLE001 — чужой текст не печатаем: в нём бывают значения
        at = traceback.extract_tb(e.__traceback__)[-1]
        print(f"{type(e).__name__}: {Path(at.filename).name}:{at.lineno}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
