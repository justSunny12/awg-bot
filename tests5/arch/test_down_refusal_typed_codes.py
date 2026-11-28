"""Уточнения сторожа данных отказа (`test_down_refusal_codes.py`) — подложенные случаи в обе стороны.

Код по объявлению `Literal` (поле носителя, ответ функции, выбор из таблицы), узкое правило «код соседа»
у `HostRefusal.why`, `detail` среди ключей текста системы и путь `path` по правилу `proto`. Каждое
уточнение пропускает своё разрешённое и не пропускает соседнее нарушение: строка подложенного кода с
пометкой `# видит:` — место, которое сторож обязан назвать (ключ и отметки), прочие — нет. Имя из
`except Класс as имя` судится по своему обработчику: два обработчика с одним именем в одной функции
(как в `core/update/ops.py`) друг другу тип не передают, в каком порядке ни стоят.
"""
from __future__ import annotations

from tests5.arch.test_down_refusal_codes import NOT_CODE, PHRASE, TEXT, refusal_data
from tests5.kit.arch import planted

_MODEL = (
    "from typing import Final, Literal, Mapping\n"
    "Why = Literal['busy', 'gone', '']\n"
    "Said = Literal['занято', 'busy']\n"
    "class Refused(Exception):\n"
    "    def __init__(self, why: Why) -> None:\n"
    "        self.why: Final[Why] = why\n"
    "        self.note: str = ''\n"
    "class Loose(Exception):\n"
    "    def __init__(self, why: str) -> None:\n"
    "        self.why: Final = why\n"
    "class Wordy(Exception):\n"
    "    why: Said\n"
    "def pick(n: int) -> Why | None:\n    return None\n"
    "def plain(n: int) -> str:\n    return ''\n"
    "TABLE: Final[Mapping[str, Why]] = {'a': 'busy'}\n"
    "LOOSE: Final[Mapping[str, str]] = {'a': 'busy'}\n")

_OPS = (
    "from awgbot.proto.errors import ApiError, HostRefusal\n"
    "from awgbot.proto.types import sys_text\n"
    "from awgbot.agent.x import model\n"
    "from awgbot.agent.x.model import LOOSE, TABLE, Refused, pick\n"
    "def good(e, n: int, r: HostRefusal, k: str, field: str):\n"
    "    try:\n        pass\n"
    "    except model.Refused as err:\n"
    "        raise ApiError('failed', {'why': err.why})\n"
    "    except Refused as err2:\n"
    "        raise ApiError('failed', {'why': err2.why})\n"
    "    why = pick(n)\n"
    "    raise ApiError('failed', {'why': why})\n"
    "    raise ApiError('failed', {'why': model.pick(n)})\n"
    "    raise ApiError('failed', {'why': TABLE.get(k, 'busy')})\n"
    "    raise ApiError('failed', {'why': TABLE[k]})\n"
    "    raise ApiError('unavailable', {'via': 'core', 'why': r.why, 'detail': r.detail})\n"
    "    raise ApiError('failed', {'why': 'io', 'detail': sys_text(e), 'os': tail(e), 'tail': errno_word(e)})\n"
    "    raise ApiError('invalid', {'path': f'body.{field}' if field else 'body', 'why': 'form'})\n"
    "    raise ApiError('failed', {'why': 'io', 'path': None if e is None else e.path, 'detail': str(e)[:32]})\n"
    "    raise ApiError('failed', {'why': 'io', 'path': clip(e.path, 256)})\n"
    "    limit: model.Why = pick(len(str(e)))\n"
    "    raise ApiError('failed', {'why': 'limit', 'limit': limit})\n"
    "def bad(e, n: int, w: model.Wordy, k: str, r: model.Refused, h: HostRefusal):\n"
    "    try:\n        pass\n"
    "    except model.Loose as err:\n"
    "        raise ApiError('failed', {'why': err.why})  # видит: why: NOT_CODE\n"
    "    raise ApiError('failed', {'why': w.why})  # видит: why: NOT_CODE\n"
    "    raise ApiError('failed', {'why': r.note})  # видит: why: NOT_CODE\n"
    "    raise ApiError('failed', {'why': h.op})  # видит: why: NOT_CODE\n"
    "    raise ApiError('failed', {'why': model.plain(n)})  # видит: why: NOT_CODE\n"
    "    raise ApiError('failed', {'why': LOOSE.get(k, 'busy')})  # видит: why: NOT_CODE\n"
    "    raise ApiError('failed', {'why': TABLE.get(k)})  # видит: why: NOT_CODE\n"
    "    raise ApiError('failed', {'why': TABLE.get(k, 'не то')})  # видит: why: NOT_CODE\n"
    "    raise ApiError('failed', {'why': e.why})  # видит: why: NOT_CODE\n"
    "    raise ApiError('failed', {'why': 'io', 'detail': sys_text(f'не вышло: {e}')})  # видит: detail: PHRASE\n"
    "    raise ApiError('failed', {'why': 'io', 'detail': str(e)})  # видит: detail: TEXT\n"
    "    raise ApiError('failed', {'why': 'io', 'path': str(e.path)})  # видит: path: TEXT\n"
    "    raise ApiError('failed', {'why': 'io', 'path': f'файл {n}'})  # видит: path: PHRASE+TEXT\n"
    "    said: str = str(e)\n"
    "    raise ApiError('failed', {'why': 'io', 'note': said})  # видит: note: TEXT\n"
    "def twins(n: int):\n"
    "    try:\n        pass\n"
    "    except Refused as e:\n"
    "        raise ApiError('failed', {'why': e.why})\n"
    "    except model.Loose as e:\n"
    "        raise ApiError('failed', {'why': e.why})  # видит: why: NOT_CODE\n"
    "    try:\n        pass\n"
    "    except model.Loose as e:\n"
    "        raise ApiError('failed', {'why': e.why})  # видит: why: NOT_CODE\n"
    "    except Refused as e:\n"
    "        raise ApiError('failed', {'why': e.why})\n")

_MARKS = {"NOT_CODE": NOT_CODE, "PHRASE": PHRASE, "TEXT": TEXT}


def _trees():
    return planted(awgbot__agent__x__model=_MODEL, awgbot__agent__x__ops=_OPS)


def _expected() -> list[str]:
    out = []
    for no, line in enumerate(_OPS.splitlines(), 1):
        if "# видит: " in line:
            key, marks = line.split("# видит: ", 1)[1].split(": ")
            out.append(f"ops.py:{no} {key}: {', '.join(sorted(_MARKS[m] for m in marks.split('+')))}")
    return sorted(out)


def test_declared_codes_system_text_and_paths_pass_and_their_neighbours_do_not():
    found = sorted(f"{p.file.rpartition('/')[2]}:{p.line} {p.what}" for p in refusal_data(_trees()))
    assert found == _expected()


def test_the_planted_good_function_alone_is_clean():
    trees = planted(awgbot__agent__x__model=_MODEL, awgbot__agent__x__ops=_OPS.split("def bad(")[0])
    assert refusal_data(trees) == []
