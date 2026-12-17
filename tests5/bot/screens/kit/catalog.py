"""Эталоны экранов: разбор файла роли, запись обратно в прежнем порядке, сравнение записей с эталоном.

Файл роли — блоки `### <id> — <заголовок>`, `> <шаг>`, строки ленты; между блоками — одна пустая строка (тело
экрана само может нести пустые строки, поэтому блок начинается строкой `### `, а не пустой). Перезапись —
только при `AWG_UPDATE_SCREENS=1` и только блоков, у которых есть сценарий: остальные эталоны 4.2.0 ждут
своего раздела нетронутыми. Лента сравнивается потоками по чатам: порядок вызовов внутри чата строгий, взаимный
порядок чатов — нет (уведомление другому человеку доставляет цикл событий после ответа на шаг, а прежняя версия
слала его до правки экрана; разные люди взаимного порядка не видят). Тело ссылки `<code>vpn://…</code>` сравнивается
маской с обеих сторон: ключи стенда и эталонов 4.2.0 разные по построению (эталоны несут и подставную ссылку, и
настоящие); всё вне тела — строго. Сколько эталонов ещё без сценария — потолок `PENDING`, только вниз: сценарий,
который пропал, и сценарий, который пришёл без опускания потолка, одинаково видны провалом.
"""
from __future__ import annotations

import difflib
import os
import pathlib
import re
from collections.abc import Mapping

HERE = pathlib.Path(__file__).resolve().parent.parent
FILES = ("admin", "client", "guest", "gateway")
UPDATE_ENV = "AWG_UPDATE_SCREENS"
PREFIX = {"admin": "adm.", "client": "cl.", "guest": "gst.", "gateway": "gw."}

# эталоны без сценария по файлам; опускается вместе с каждым новым сценарием
PENDING: dict[str, int] = {"admin": 737, "client": 207, "guest": 62, "gateway": 183}

_BLOCK = re.compile(r"(?m)^### ")
# строка-голова вызова ленты (`tape.serialize`): за ней — тело и кнопки этого вызова; адресат — хвост « → чат …»
_CALL = re.compile(r"(?:\+ (?:send|animation|document|photo) #\d+|= (?:edit|caption|markup) #\d+|- (?:delete|markup off) #\d+|! |~|\? )")
_TO = re.compile(r" → чат (.+)$")
_HEAD = re.compile(r"### (\S+)(?: — (.*))?")
# тело ссылки на конфигурацию: от `vpn://` до `</code>` в пределах строки, без разметки внутри; пустое тело — не
# ссылка, а провал выдачи, маска его не прячет
_VPN = re.compile(r"(<code>vpn://)[^<\n]+(</code>)")
_VPN_MASK = r"\1…\2"

Blocks = dict[str, tuple[str, str]]   # id → (заголовок, блок целиком с заголовком, с «\n» в конце)


def header(block: str) -> tuple[str, str]:
    """(id, заголовок) первой строки блока."""
    m = _HEAD.fullmatch(block.split("\n", 1)[0])
    assert m is not None, f"блок не начинается с «### <id> — <заголовок>»: {block[:60]!r}"
    return m.group(1), m.group(2) or ""


def parse(text: str) -> Blocks:
    """Файл эталонов → {id: (заголовок, блок)} в порядке файла; повтор id — ошибка."""
    starts = [m.start() for m in _BLOCK.finditer(text)]
    assert starts and starts[0] == 0, "файл эталонов начинается не с «### »"
    out: Blocks = {}
    for i, s in enumerate(starts):
        last = i + 1 == len(starts)
        chunk = text[s:len(text) if last else starts[i + 1]]
        assert chunk.endswith("\n" if last else "\n\n"), f"блоки не разделены пустой строкой: {chunk[:60]!r}"
        block = chunk if last else chunk[:-1]
        sid, title = header(block)
        assert sid not in out, f"id {sid} повторён"
        out[sid] = (title, block)
    return out


def streams(block: str) -> tuple[list[str], dict[str, list[list[str]]]]:
    """Блок → (заголовок и шаг, {адресат: вызовы по порядку}); вызов — голова с телом и кнопками. Адресат —
    подпись чужого чата из головы; чат снимка — пустая строка."""
    lines = block.rstrip("\n").split("\n")
    out: dict[str, list[list[str]]] = {}
    current: list[str] | None = None
    for line in lines[2:]:
        if _CALL.match(line):
            to = _TO.search(line)
            current = [line]
            out.setdefault(to.group(1) if to is not None else "", []).append(current)
        else:
            assert current is not None, f"строка ленты до первого вызова: {line!r}"
            current.append(line)
    return lines[:2], out


def same(want: str, got: str) -> bool:
    """Блоки равны как потоки по чатам: заголовок и шаг — те же, у каждого чата — те же вызовы в том же порядке;
    тела ссылок `vpn://` — под маской."""
    if want == got:
        return True
    want, got = masked(want), masked(got)
    return want == got or streams(want) == streams(got)


def masked(block: str) -> str:
    """Блок с телами ссылок `<code>vpn://…</code>` под маской; число ссылок и всё вокруг них — как было."""
    return _VPN.sub(_VPN_MASK, block)


def dump(blocks: Blocks) -> str:
    return "\n".join(block for _, block in blocks.values())


def load(name: str, folder: pathlib.Path = HERE) -> Blocks:
    return parse((folder / f"{name}.txt").read_text(encoding="utf-8"))


def updating() -> bool:
    return os.environ.get(UPDATE_ENV) == "1"


def check(name: str, got: Mapping[str, str], folder: pathlib.Path = HERE) -> None:
    """Записи сценариев {id: блок} против эталонов файла роли. Расхождение — провал с диффом; при
    `AWG_UPDATE_SCREENS=1` — перезапись этих блоков (новый id — в конец файла), прочие не трогаются."""
    path = folder / f"{name}.txt"
    want = parse(path.read_text(encoding="utf-8"))
    wrong = sorted(sid for sid in got if not sid.startswith(PREFIX[name]))
    assert not wrong, f"{name}: id не своей роли — {wrong}"
    if updating():
        merged = dict(want)
        for sid, block in got.items():
            if sid in want and same(want[sid][1], block):
                continue                              # эталон тот же по чатам: порядок чатов в файле не трогаем
            merged[sid] = (header(block)[1], block)
        if merged != want:
            path.write_text(dump(merged), encoding="utf-8")
        return
    out = []
    for sid, block in got.items():
        if sid not in want:
            out.append(f"{sid}: эталона нет ({UPDATE_ENV}=1 — записать)")
        elif not same(want[sid][1], block):
            out.append("".join(difflib.unified_diff(want[sid][1].splitlines(True), block.splitlines(True),
                                                    f"{name}.txt {sid} (эталон)", f"{sid} (снято)")))
    assert not out, f"экраны разошлись с эталоном ({UPDATE_ENV}=1 — перезаписать):\n" + "\n".join(out)


def pending_problems(name: str, covered: set[str], folder: pathlib.Path = HERE,
                     ceiling: Mapping[str, int] = PENDING) -> list[str]:
    """Счёт эталонов без сценария против потолка: больше — сценарий пропал, меньше — опусти потолок."""
    left = len(set(load(name, folder)) - covered)
    top = ceiling[name]
    if left > top:
        return [f"{name}: эталонов без сценария {left} > {top} — сценарий пропал"]
    if left < top:
        return [f"{name}: эталонов без сценария {left} < {top} — опусти PENDING[{name!r}] до {left}"]
    return []
