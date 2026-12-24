"""Эталоны экранов: разбор файлов разделов, запись обратно в прежнем порядке, сравнение записей с эталоном.

Эталоны роли — каталог `<роль>/`, файл — раздел-владелец (`kit/owners.py`). Экраны 4.2.0, у которых сценария ещё нет,
лежат отдельно — `pending/<роль>/<раздел>.txt`: их место и есть счёт «без сценария», общего числа, которое правил бы
каждый раздел, нет. Сценарий пришёл — `AWG_UPDATE_SCREENS=1` переносит его блок в файл раздела; пропал — блок остался
в файле раздела без сценария, и это провал (`misplaced`).

Файл — блоки `### <id> — <заголовок>`, `> <шаг>`, строки ленты; между блоками — одна пустая строка (тело
экрана само может нести пустые строки, поэтому блок начинается строкой `### `, а не пустой). Перезапись —
только при `AWG_UPDATE_SCREENS=1` и только блоков, у которых есть сценарий: остальные эталоны 4.2.0 ждут
своего раздела нетронутыми. Лента сравнивается потоками по чатам: порядок вызовов внутри чата строгий, взаимный
порядок чатов — нет (уведомление другому человеку доставляет цикл событий после ответа на шаг, а прежняя версия
слала его до правки экрана; разные люди взаимного порядка не видят). Тело ссылки `<code>vpn://…</code>` сравнивается
маской с обеих сторон: ключи стенда и эталонов 4.2.0 разные по построению (эталоны несут и подставную ссылку, и
настоящие); всё вне тела — строго.
"""
from __future__ import annotations

import contextlib
import difflib
import fcntl
import os
import pathlib
import re
from collections.abc import Iterator, Mapping

from .owners import OWNERS, owner

HERE = pathlib.Path(__file__).resolve().parent.parent
FILES = tuple(OWNERS)                            # роли: каталог эталонов у каждой
WAITING = "pending"
UPDATE_ENV = "AWG_UPDATE_SCREENS"
PREFIX = {"admin": "adm.", "client": "cl.", "guest": "gst."}

_BLOCK = re.compile(r"(?m)^### ")
# строка-голова вызова ленты (`tape.serialize`): за ней — тело и кнопки этого вызова; адресат — хвост « → чат …»
_CALL = re.compile(r"(?:\+ (?:send|animation|document|photo|album) #\d+|= (?:edit|caption|media|markup) #\d+|- (?:delete|markup off) #\d+|! |~|\? )")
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


def _path(name: str, section: str, folder: pathlib.Path, *, waiting: bool) -> pathlib.Path:
    return (folder / WAITING / name if waiting else folder / name) / f"{section}.txt"


# Разбор файла эталонов роли — на процесс: модули снимков зовут `load` при импорте, по разу на снимок, и каждый
# рабочий процесс прогона разбирал каталог роли (0,9 МБ) сотни раз. Память — только для эталонов дерева и только без
# перезаписи (`AWG_UPDATE_SCREENS=1` пишет их в том же процессе): ключ — путь, время правки и размер файла, запись
# (`_write`) память сбрасывает. Каталоги тестов (`folder=`) читаются с диска всегда.
_PARSED: dict[tuple[str, int, int], Blocks] = {}


def _read(path: pathlib.Path) -> Blocks:
    if not path.exists():
        return {}
    if updating() or not path.is_relative_to(HERE):
        return parse(path.read_text(encoding="utf-8"))
    st = path.stat()
    key = (str(path), st.st_mtime_ns, st.st_size)
    if key not in _PARSED:
        _PARSED[key] = parse(path.read_text(encoding="utf-8"))
    return dict(_PARSED[key])                         # своя копия: зовущий вправе её менять


def _write(path: pathlib.Path, blocks: Blocks) -> None:
    """Файл раздела; блоков не осталось — файла нет."""
    _PARSED.clear()
    if blocks:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(dump(blocks), encoding="utf-8")
    else:
        path.unlink(missing_ok=True)


def part(name: str, *, waiting: bool, folder: pathlib.Path = HERE) -> Blocks:
    """Эталоны роли под сценарием или ждущие его; блок не в файле своего раздела — ошибка."""
    out: Blocks = {}
    for path in sorted((folder / WAITING / name if waiting else folder / name).glob("*.txt")):
        for sid, found in _read(path).items():
            assert owner(name, sid) == path.stem, f"{path.name}: эталон {sid} — раздела {owner(name, sid)}"
            assert sid not in out, f"id {sid} повторён"
            out[sid] = found
    return out


def load(name: str, folder: pathlib.Path = HERE) -> Blocks:
    """Все эталоны роли: под сценарием и ждущие его."""
    live, waiting = part(name, waiting=False, folder=folder), part(name, waiting=True, folder=folder)
    assert not live.keys() & waiting.keys(), f"{name}: и под сценарием, и ждут — {sorted(live.keys() & waiting.keys())}"
    return {**live, **waiting}


def updating() -> bool:
    return os.environ.get(UPDATE_ENV) == "1"


@contextlib.contextmanager
def _alone(folder: pathlib.Path) -> Iterator[None]:
    """Перезапись — по одной: снимки раздела снимают несколько процессов прогона сразу, файл у них общий."""
    fd = os.open(folder, os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def _put(name: str, sid: str, block: str, folder: pathlib.Path) -> None:
    """Блок — в файл раздела: на своём месте, новый и пришедший из ждущих — в конец."""
    section = owner(name, sid)
    path, before = (_path(name, section, folder, waiting=w) for w in (False, True))
    live, waiting = _read(path), _read(before)
    held = live.get(sid) or waiting.get(sid)
    if held is not None and same(held[1], block):
        block = held[1]                               # эталон тот же по чатам: порядок чатов в файле не трогаем
    if sid not in live or live[sid][1] != block:
        live[sid] = (header(block)[1], block)
        _write(path, live)
    if waiting.pop(sid, None) is not None:
        _write(before, waiting)


def check(name: str, got: Mapping[str, str], folder: pathlib.Path = HERE) -> None:
    """Записи сценариев {id: блок} против эталонов роли. Расхождение — провал с диффом; при
    `AWG_UPDATE_SCREENS=1` — перезапись этих блоков, прочие не трогаются."""
    wrong = sorted(sid for sid in got if not sid.startswith(PREFIX[name]))
    assert not wrong, f"{name}: id не своей роли — {wrong}"
    if updating():
        with _alone(folder):
            for sid, block in got.items():
                _put(name, sid, block, folder)
        return
    want, out = load(name, folder), []
    for sid, block in got.items():
        if sid not in want:
            out.append(f"{sid}: эталона нет ({UPDATE_ENV}=1 — записать)")
        elif not same(want[sid][1], block):
            where = f"{name}/{owner(name, sid)}.txt"
            out.append("".join(difflib.unified_diff(want[sid][1].splitlines(True), block.splitlines(True),
                                                    f"{where} {sid} (эталон)", f"{sid} (снято)")))
    assert not out, f"экраны разошлись с эталоном ({UPDATE_ENV}=1 — перезаписать):\n" + "\n".join(out)


def misplaced(name: str, covered: set[str], folder: pathlib.Path = HERE) -> list[str]:
    """Эталоны не на своём месте: под сценарием, а лежат среди ждущих, и наоборот — сценарий пропал."""
    live, waiting = part(name, waiting=False, folder=folder), part(name, waiting=True, folder=folder)
    return ([f"{sid}: сценарий пропал" for sid in live if sid not in covered]
            + [f"{sid}: сценарий есть — перенеси в файл раздела ({UPDATE_ENV}=1)" for sid in waiting if sid in covered])
