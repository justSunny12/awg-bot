"""Правила ответов подставных программ — общие для программы на диске подставного корня
(`fakeprog.py`) и для исполнителя программ гостевой зоны (`zone.py`).

Только стандартная библиотека: модуль грузит процесс подставной программы под `python -I`.

Каталог состояния (`FakeSystem.state`):
- `rules.json` — список правил по порядку заведения;
- `journal.jsonl` — запуск: строка на вызов, пишется ДО ответа (по ней тест ждёт «программа
  уже идёт»);
- `done.jsonl` — конец: строка на вызов, доведённый до ответа (снятый по сроку её не пишет);
- `counts/<номер правила>` — сколько раз правило отвечало (байт на ответ);
- `gates/<имя>` — открытые ворота: программа с `gate` ждёт появления файла.

Правило: `prog` — имя программы; `args` — с чего начинаются аргументы; `has` — какие слова
обязаны встретиться среди аргументов; `answers` — ответы по очереди (последний повторяется).
Из подходящих правил берётся то, где названо больше слов (`args` и `has` вместе), из равных —
заведённое позже. Ответ: `out`, `err` (текст), `code`, `delay` (с), `gate` (имя ворот),
`hang` (не отвечать вовсе — до снятия), `ignore_term` (не умирать от SIGTERM), `handler`
(`модуль:функция` — ответ считает функция `(args, stdin, state) -> (out, err, code)`), `state`.
"""
from __future__ import annotations

import json
import os
from typing import Any

RULES = "rules.json"
JOURNAL = "journal.jsonl"
DONE = "done.jsonl"
COUNTS = "counts"
GATES = "gates"
HANG_CAP_S = 300.0          # подставная программа «не отвечает» не дольше этого, даже если её никто не снял


def load(state: str) -> list[dict[str, Any]]:
    try:
        with open(os.path.join(state, RULES), encoding="utf-8") as f:
            found: list[dict[str, Any]] = json.load(f)
            return found
    except FileNotFoundError:
        return []


def save(state: str, rules: list[dict[str, Any]]) -> None:
    path = os.path.join(state, RULES)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(rules, f, ensure_ascii=False)
    os.replace(tmp, path)


def pick(rules: list[dict[str, Any]], prog: str, args: list[str]) -> tuple[int, dict[str, Any]] | None:
    """Правило для вызова: самое подробное, из равных — позднее; нет подходящего — `None`."""
    best: tuple[tuple[int, int], int, dict[str, Any]] | None = None
    for i, rule in enumerate(rules):
        if rule["prog"] != prog:
            continue
        head = list(rule.get("args", ()))
        has = list(rule.get("has", ()))
        if args[:len(head)] != head or any(word not in args for word in has):
            continue
        score = (len(head) + len(has), i)
        if best is None or score >= best[0]:
            best = (score, i, rule)
    return None if best is None else (best[1], best[2])


def bump(state: str, index: int) -> int:
    """Отметить ответ правила `index`; ответ — сколько раз оно отвечало до этого."""
    folder = os.path.join(state, COUNTS)
    os.makedirs(folder, exist_ok=True)
    fd = os.open(os.path.join(folder, str(index)), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    try:
        os.write(fd, b".")
        return os.fstat(fd).st_size - 1
    finally:
        os.close(fd)


def answer(state: str, prog: str, args: list[str]) -> tuple[int | None, dict[str, Any]]:
    """Номер правила и ответ для вызова; без правила — `(None, {})`: код 0 без вывода."""
    picked = pick(load(state), prog, args)
    if picked is None:
        return None, {}
    index, rule = picked
    answers = rule["answers"]
    seen = bump(state, index)
    return index, dict(answers[min(seen, len(answers) - 1)])


def append(state: str, name: str, entry: dict[str, Any]) -> None:
    """Строка журнала одной записью (O_APPEND): параллельные программы строк не смешивают."""
    line = (json.dumps(entry, ensure_ascii=False) + "\n").encode("utf-8")
    fd = os.open(os.path.join(state, name), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    try:
        os.write(fd, line)
    finally:
        os.close(fd)


def read(state: str, name: str) -> list[dict[str, Any]]:
    try:
        with open(os.path.join(state, name), encoding="utf-8") as f:
            return [json.loads(line) for line in f if line.strip()]
    except FileNotFoundError:
        return []


def gate_open(state: str, gate: str) -> bool:
    return os.path.exists(os.path.join(state, GATES, gate))
