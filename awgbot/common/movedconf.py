"""
movedconf.py — след перенесённого раздела настроек в app.yaml.

Выпуск 4.2.0 перенёс раздел `reserve` из app.yaml в reserve.yaml и оставил в
app.yaml его копию для отката на прежние версии — с меткой переноса (`moved`)
и двумя строками комментария над ней. Код этой линии раздел в app.yaml не
читает: копия — мёртвые настройки, которые администратор правит, а бот не
читает. Снимает её одно правило в двух местах: вторая половина обновления —
в живом app.yaml (после снимка данных), восстановление копии 4.x — в
распакованной копии до слияния (слияние настроек берёт app.yaml копии за основу
и лишних разделов не снимает, а шаг обновления, который убрал бы раздел, после
восстановления уже не придёт).

Есть ли раздел, решает тот же разбор, что у модуля настроек (PyYAML): файл,
который он не разбирает, раздела для бота не несёт, и его не трогают. Снятие —
ruamel (комментарии и остальное — как были), затем строки комментария 4.2.0
над разделом: ruamel держит их за концом предыдущего ключа.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Final

import yaml  # type: ignore[import-untyped]  # заглушек типов PyYAML в окружении нет

SECTION: Final = "reserve"
MARK: Final = "moved"                    # метка переноса внутри копии раздела: «moved: reserve.yaml»
COMMENTS: Final = ("# Этот раздел перенесён в reserve.yaml", "# Редактируй reserve.yaml:")


def _replace(path: Path, text: str) -> None:
    tmp = path.with_suffix(".yaml.tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def drop_reserve_copy(app: Path, *, marked_only: bool = False) -> bool:
    """Копию раздела `reserve` — прочь из `app` вместе с комментарием над ней;
    `True` — снята. Раздела нет, файла нет или он не разбирается как настройки —
    ничего, файл не тронут; `marked_only` — раздел без метки переноса тоже не
    трогается. ruamel файл не разобрал (ручная правка с повтором ключа) —
    исключение разбора как есть, файл не тронут."""
    from ruamel.yaml import YAML
    try:
        with app.open(encoding="utf-8") as f:
            data: Any = yaml.safe_load(f) or {}
    except FileNotFoundError:
        return False
    except yaml.YAMLError:
        return False
    if not isinstance(data, dict) or SECTION not in data:
        return False
    if marked_only and not (isinstance(data[SECTION], dict) and MARK in data[SECTION]):
        return False
    rt = YAML()
    rt.preserve_quotes = True
    with app.open(encoding="utf-8") as f:
        doc = rt.load(f) or {}
    if isinstance(doc, dict) and SECTION in doc:
        del doc[SECTION]
        tmp = app.with_suffix(".yaml.tmp")
        with tmp.open("w", encoding="utf-8") as f:
            rt.dump(doc, f)
        os.replace(tmp, app)
    lines = app.read_text(encoding="utf-8").splitlines(keepends=True)
    keep = [ln for ln in lines if not ln.startswith(COMMENTS)]
    if len(keep) != len(lines):
        _replace(app, "".join(keep))
    return True
