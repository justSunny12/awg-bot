"""Сторож причин отказов провода: причина — кодовое слово, а не фраза.

В `awgbot/proto/**/*.py` проверяются данные отказа — словарь с ключом `"why"`
(литералом `{…}` или `dict(why=…)`), словарь, переданный вторым аргументом
(или `data=`) в `ApiError`/`RemoteError`, запись `данные["ключ"] = …` в такой
словарь — и вызов `invalid(path, why, want)`:

- `why` — строковый литерал вида `[a-z][a-z0-9_]*` или константа модуля с
  таким значением; имя переменной — только параметр самого `invalid` (его
  вызовы проверяются здесь же); всё прочее (локальная переменная, атрибут,
  f-строка, склейка) — провал: статически не проверить — значит нельзя;
- `want` — имя типа или кодовое слово: литерал-идентификатор, имя, атрибут
  (`cls.__name__`); фраза, f-строка, склейка — провал;
- `os` — единственное место свободного текста (текст ошибки системы) и только
  обрезанный: `str(имя)[:N]` или `clip(…)`;
- `path` — путь до места: литералы без пробелов, имена и атрибуты, склейка и
  f-строка из них, срез самого пути; значение с провода — только `clip(…)`;
- любой другой ключ — белый список: литерал-кодовое слово (или пустая
  строка), число, булево, `None`, константа модуля (или константа proto,
  импортированная по имени или модулем) с таким значением, `clip(…)`,
  `len(…)`, целые выражения из них и короткий перечень `KNOWN_VALUES` — свои
  значения процесса, не с провода, каждое с пояснением; всё прочее —
  сырое значение с провода, атрибут исключения, `str`, `.decode()`, срез —
  провал;
- данные отказа собираются явно: в словарь не вливаются чужие данные
  (`**…`, кроме `invalid(…).data`), `dict(…)` — только с ключами-словами,
  `update` и `|=` — только литералом; аргумент данных `ApiError`/`RemoteError`
  и второй элемент `Outcome(error=…)` — словарь, собранный явно, или имя
  такого словаря;
- `invalid(*…)` разворачивается, если это литерал кортежа или списка, иначе
  провал; `invalid(**…)` — провал.

Цена ошибки: причина уходит по проводу в другую часть и в журнал; фраза в ней
— это текст для человека, который провод выдаёт вместо клиента: язык и
формулировку не поменять без новой версии провода, клиент не может разобрать
причину и выбрать реакцию, а сторож терминов и вычитка таких строк не видят;
текст исключения под чужим ключом уносит наружу пути и подробности хоста.
Текст для человека рисует клиент по кодовому слову.
"""
from __future__ import annotations

import textwrap
from pathlib import Path

import pytest

from tests5.kit.arch import PKG, ROOT, closed_list_problems, data_lines, module_name
from tests5.kit.arch.reasons import RULE, bad_reasons

def _proto() -> list[Path]:
    return [p for p in sorted((PKG / "proto").rglob("*.py")) if "__pycache__" not in p.parts]


# Нарушения на нынешнем дереве — «файл: что» без номера строки; закрыт в обе стороны, только убывает.
LISTED = Path(__file__).resolve().parent / "reasons.txt"
LISTED_MAX = 4


def _found() -> list[str]:
    return [f"{p.relative_to(ROOT).as_posix()}:{hit}" for p in _proto()
            for hit in bad_reasons(p.read_text(encoding="utf-8"), module_name(p))]


def test_every_refusal_reason_in_proto_is_a_code_word():
    listed = set(data_lines(LISTED))
    bad = [hit for hit in _found() if _key(hit) not in listed]
    assert not bad, f"{RULE}:\n" + "\n".join(bad)


def _key(hit: str) -> str:
    rel, _, rest = hit.partition(":")
    return f"{rel}: {rest.partition(': ')[2]}"


def test_the_listed_violations_only_shrink():
    grown, gone = closed_list_problems({_key(h) for h in _found()}, LISTED, LISTED_MAX)
    assert not gone, "перечень нарушений причин сужается:\n" + gone
    assert not grown, grown


def test_the_scan_has_something_to_check():
    """Сторож не пуст: причины в proto находятся (иначе он зелёный по пустоте)."""
    files = _proto()
    assert len(files) >= 10, f"обход proto видит {len(files)} файлов — сторож смотрит не туда"
    src = "\n".join(p.read_text(encoding="utf-8") for p in files)
    assert src.count('"why"') >= 5 and "invalid(" in src


@pytest.mark.parametrize("line, bad", [
    ('raise ApiError("frame", {"why": "meta_extra"})', False),
    ('raise invalid(path, "not_listed")', False),
    ('raise invalid(path, why="type", want="str")', False),
    ('raise ApiError("frame", {"why": "params — объект"})', True),
    ('raise ApiError("frame", {"why": "no such fd"})', True),
    ('raise ApiError("frame", {"why": "Meta"})', True),
    ('raise ApiError("frame", {"why": f"fd_{n}"})', True),
    ('raise ApiError("frame", {"why": "fd_" + str(n)})', True),
    ('raise ApiError("frame", {**data, "why": "нет поля"})', True),
    ('raise invalid(path, "нужен объект")', True),
    ('raise invalid(path, why=f"type {name}")', True),
    ('x = {"path": "$", "want": "нужен объект"}', False),          # без why и не в ApiError — не отказ
])
def test_the_guard_catches_phrases_and_spares_code_words(line, bad):
    """Сторож сторожа: кириллица, пробел, заглавные, f-строка и склейка ловятся;
    кодовое слово и другие ключи вне данных отказа — нет."""
    assert bool(bad_reasons(line + "\n")) is bad, (line, bad_reasons(line + "\n"))


# шесть обходов третьего ревью и их родня
@pytest.mark.parametrize("src", [
    'raise ApiError("frame", dict(why="фраза с пробелом"))',
    'raise ApiError("frame", dict(path="$", why="нет поля"))',
    'data = {}\ndata["why"] = "фраза"\nraise ApiError("frame", data)',
    'def f(e):\n    data = {"why": "io"}\n    data["detail"] = str(e)\n    raise ApiError("failed", data)',
    'raise invalid(path, "type", "нужен объект")',
    'raise invalid(path, "type", want="нужен объект")',
    'raise invalid(path, "type", f"тип {name}")',
    'raise invalid(f"$.{str(e)}", "extra_arg")',
    'raise ApiError("failed", {"why": "io", "detail": str(e)})',
    'def f(e):\n    data = {}\n    data["detail"] = str(e)\n    raise ApiError("failed", data)',
    'def f(e):\n    data = {"why": "io"}\n    data["os"] = str(e)\n    raise ApiError("failed", data)',
    'raise ApiError("failed", {"why": "io", "detail": str(e)[:120]})',
    'raise ApiError("failed", {"why": "io", "detail": repr(e)})',
    'raise ApiError("failed", {"why": "io", "detail": "диск переполнен"})',
    'raise ApiError("failed", {"why": "io", "detail": f"{e}"})',
    'raise ApiError("failed", {"why": "io", "detail": "{}".format(e)})',
    'raise ApiError("failed", {"why": "io", "os": str(e)})',
    'raise ApiError("failed", {"detail": str(e)})',
    'raise RemoteError("failed", data={"detail": "нет связи"}, via=v)',
    'raise invalid(*("p", "нет поля"))',
    'raise invalid(*["p", "нет поля"])',
    'raise invalid(*args)',
    'raise invalid(**kw)',
    'WHY = "нет поля"\nraise ApiError("frame", {"why": WHY})',
    'WHY: str = "нет поля"\nraise invalid(path, WHY)',
    'WANT = "нужен объект"\nraise invalid(path, "type", WANT)',
    'DETAIL = "диск переполнен"\nraise ApiError("failed", {"why": "io", "detail": DETAIL})',
    'def f(why):\n    raise ApiError("frame", {"why": why})',
    'def f():\n    why = pick()\n    raise ApiError("frame", {"why": why})',
    'raise ApiError("frame", {"why": e.data["why"]})',
    'raise ApiError("frame", {"why": WHY_TABLE[n]})',
    # белый список значений: сырое с провода, атрибуты исключения, слитые чужие данные
    'def f(extra):\n    raise ApiError("frame", {"why": "meta_extra", "key": sorted(extra)[0]})',
    'def f(key):\n    raise ApiError("frame", {"why": "x", "key": key})',
    'def f(e):\n    raise ApiError("unavailable", {"why": "io", "detail": e.strerror})',
    'def f(e):\n    raise ApiError("unavailable", {"why": "io", "file": e.filename})',
    'def f(e):\n    raise ApiError("unavailable", {"why": "io", "d": e.args[0]})',
    'def f(raw):\n    raise ApiError("failed", {"why": "x", "tail": raw.decode()})',
    'def f(e):\n    raise ApiError("failed", {"why": "x", **e.data})',
    'def f(e):\n    raise ApiError("failed", {**e.data, "why": "x"})',
    'def f(e):\n    raise ApiError("failed", dict(e.data))',
    'def f(e):\n    raise ApiError("failed", dict(**e.data, why="x"))',
    'def f(e):\n    raise ApiError(e.name, e.data)',
    'def f(e):\n    raise ApiError("failed", {k: v for k, v in e.data.items()})',
    'def f(e):\n    d = dict(e.data)\n    raise ApiError("failed", d)',
    'def f(e):\n    d = {"why": "x"}\n    d.update(e.data)\n    raise ApiError("failed", d)',
    'def f(e):\n    d = {"why": "x"}\n    d |= e.data\n    raise ApiError("failed", d)',
    'def f():\n    d = {"why": "x"}\n    d.update({"hint": "Bad phrase"})\n    raise ApiError("failed", d)',
    'def f(e):\n    d = {"why": "x"}\n    d["tail"] = e.tail\n    raise ApiError("failed", d)',
    'def f(e):\n    raise ApiError("failed", data={"why": "x", "tail": e.tail})',
    'def f(e):\n    return Outcome(error=(e.name, dict(e.data)))',
    'def f(e):\n    raise ApiError("failed", {"why": "x", "m": "%s" % e})',
    'def f(e):\n    raise ApiError("failed", {"why": "x", "m": [str(e)]})',
    'def f(e):\n    raise ApiError("failed", {"why": "x", "m": {"text": str(e)}})',
    'def f(e):\n    raise ApiError("failed", {"why": "x", "m": e.a if e else 1})',
    'def f(e):\n    raise ApiError("failed", {"why": e.data.get("why")})',
    'def f(e):\n    raise ApiError("failed", {"why": "x", "cause": e.data.get("why", "")})',
    'raise ApiError("version", {"v": self._v, "build": self._build[:12]})',
    'raise RemoteError(name, {"op": label[:64], "why": "io"}, via=v)',
    'raise ApiError("x", {"why": "x", "n": len(x) + "a"})',
    'MAX = "много"\nraise ApiError("limit", {"why": "line", "max": MAX})',
    # путь — без среза значения с провода; текст системы — только str(имя)[:N]
    'raise invalid(f"$.{str(key)[:64]}", "extra_arg")',
    'raise invalid(f"$.{key.decode()}", "extra_arg")',
    'def f(e):\n    raise ApiError("unavailable", {"why": "x", "os": e.args[0][:120]})',
    'def f(e):\n    raise ApiError("unavailable", {"why": "x", "os": e.strerror})',
], ids=lambda s: s.splitlines()[-1][:60])
def test_the_guard_catches_the_review_bypasses(src):
    """Сторож сторожа: фраза через `dict(...)`, через запись по ключу, третьим
    аргументом `invalid`, текст исключения под чужим ключом или необрезанным под
    `os`, развёрнутые аргументы, константа модуля с фразой, причина из
    переменной, которую статически не проверить, сырое значение с провода и
    атрибуты исключения вне белого списка, влитые чужие данные (`**`,
    `dict(…)`, `update`, `|=`), срез вместо `clip` — каждое ловится."""
    assert bad_reasons(src + "\n"), f"не пойман обход:\n{src}"


@pytest.mark.parametrize("src", [
    'WHY = "missing_field"\nraise ApiError("frame", {"why": WHY})',
    'WANT = "object"\nraise invalid(path, "type", WANT)',
    'raise invalid(*("p", "missing_field"))',
    'raise invalid(path, "type", cls.__name__)',
    'raise invalid(path, "type", name)',
    'raise invalid(f"{path}.{name}", "missing_field")',
    'raise ApiError("invalid", {"path": f"$.{name}", "why": "no_such_fd"})',
    'raise RemoteError("unavailable", {"why": "connect", "os": str(e)[:120]}, via=via)',
    'raise ApiError("failed", {"why": "io", "os": clip(e, 120)})',
    'raise ApiError("frame", {"why": "meta_extra", "key": clip(sorted(extra)[0])})',
    'raise ApiError("busy", {"retry": True, "why": "executor"})',
    'from awgbot.proto.frame import MAX_LINE\nraise ApiError("limit", {"why": "line", "max": MAX_LINE})',
    'from awgbot.proto import frame\nraise ApiError("limit", {"why": "batch_size", "max": frame.MAX_BATCH})',
    'MAX: Final[int] = 1 << 20\nraise ApiError("limit", {"why": "line", "max": MAX})',
    'raise ApiError("limit", {"why": "line", "max": 2 * len(buf) + 1, "n": -1})',
    'raise invalid(f"$.{clip(key)}", "extra_arg")',
    'raise ApiError("invalid", {**invalid(path, "below_min").data, "min": lo})',
    'raise ApiError("unavailable", {"via": clip(e.via), "code": e.name})',
    'raise ApiError("internal", {"rid": rid})',
    'raise ApiError("timeout", {"op": "batch", "ms": limit})',
    'raise RemoteError(name, {"op": clip(label), "why": "io", "os": str(e)[:120]}, via=self._via)',
    'def f():\n    data = {"why": "io"}\n    data["n"] = len(x)\n    data.update({"retry": True})\n'
    '    raise ApiError("busy", data)',
    'def invalid(path, why, want=None):\n'
    '    data = {"path": path if len(path) <= 160 else "…" + path[-159:], "why": why}\n'
    '    if want is not None:\n        data["want"] = want\n    return ApiError("invalid", data)',
    'log.warning("не удалось: %s", str(e))',
    'msg = {"text": "обычная строка не отказа"}',
], ids=lambda s: s.splitlines()[-1][:60])
def test_the_guard_spares_code_words_names_and_trimmed_system_text(src):
    """Сторож сторожа: константа с кодовым словом (и константа proto,
    импортированная по имени или модулем), целое выражение, развёрнутый литерал
    с кодовым словом, имя типа, путь из имён полей и `clip`, текст ошибки
    системы `str(e)[:N]` под `os`, значения с провода через `clip`, данные
    `invalid(…).data`, короткий перечень своих значений, сам `invalid` со
    своими параметрами и строки вне данных отказа — не попадание."""
    assert bad_reasons(src + "\n") == [], (src, bad_reasons(src + "\n"))


_REISSUE = textwrap.dedent("""\
    class ApiError(Exception):
        def copy(self):
            return ApiError(self.name, self.data)

        def from_neighbour(self):
            return ApiError(self.name, {**self.data, "remote": True})


    class RemoteError(ApiError):
        @classmethod
        def of(cls, error, via):
            return cls(error.name, error.data, via=via) and RemoteError(error.name, error.data, via=via)
    """)


def test_reissue_methods_are_allowed_only_in_the_errors_module():
    """Перевыпуск отказа — методами класса отказа в errors.py: там свои
    `self.data` и данные параметра-отказа `RemoteError.of` законны; тот же
    текст в другом модуле proto — нарушение (пусть зовут методы)."""
    assert bad_reasons(_REISSUE, "awgbot.proto.errors") == []
    other = bad_reasons(_REISSUE, "awgbot.proto.dispatch")
    assert len(other) == 4, other                          # copy, from_neighbour, of: cls(…) и RemoteError(…)


@pytest.mark.parametrize("src", [
    # не метод класса отказа / не self / не тот параметр / влито с фразой
    'def copy(self):\n    return ApiError(self.name, self.data)',
    'class Other:\n    def copy(self):\n        return ApiError(self.name, self.data)',
    'class ApiError(Exception):\n    def copy(self, other):\n        return ApiError(other.name, other.data)',
    'class ApiError(Exception):\n    @classmethod\n    def make(self, e):\n        return ApiError(e.name, self.data)',
    'class ApiError(Exception):\n    def tag(self):\n        return ApiError(self.name, {**self.data, "note": "фраза тут"})',
    'class ApiError(Exception):\n    def tag(self, e):\n        return ApiError(self.name, {**e.data, "remote": True})',
    'class RemoteError(ApiError):\n    @classmethod\n    def of(cls, error, via):\n'
    '        return RemoteError(error.name, {**error.data}, via=via)',
    'class RemoteError(ApiError):\n    @classmethod\n    def other(cls, error, via):\n'
    '        return RemoteError(error.name, error.data, via=via)',
], ids=lambda s: s.splitlines()[-1].strip()[:60])
def test_reissue_exception_is_exactly_that_narrow(src):
    """Сторож сторожа: исключение не шире названного — функция вне класса,
    чужой класс, чужой параметр, `self.data` в методе класса, влитые с фразой
    или чужие данные, `**error.data` в `of`, другой метод `RemoteError` — ловятся
    и в errors.py."""
    assert bad_reasons(src + "\n", "awgbot.proto.errors"), src


_FROM_WIRE = textwrap.dedent("""\
    class ApiError(Exception):
        @classmethod
        def from_wire(cls, code, message, data):
            name = NAMES.get(code) if isinstance(code, int) and not isinstance(code, bool) else None
            payload = dict(data) if isinstance(data, dict) else {}
            if name is None:
                payload = {"code": code, "message": message, **payload}
                name = "internal"
            return cls(name, payload)
    """)


def test_from_wire_is_the_only_wire_entry_and_is_pinned_word_for_word():
    """Отказ соседа входит с провода только через `ApiError.from_wire` в errors.py:
    его тело законно дословно; второй classmethod с тем же телом, тот же метод в
    другом модуле, правка тела и новое в нём — нарушение."""
    assert bad_reasons(_FROM_WIRE, "awgbot.proto.errors") == []
    twin = _FROM_WIRE.replace("def from_wire(", "def from_peer(")
    assert bad_reasons(twin, "awgbot.proto.errors"), "второй вход с провода под другим именем"
    assert bad_reasons(_FROM_WIRE, "awgbot.proto.dispatch"), "тот же метод в другом модуле"
    edited = _FROM_WIRE.replace('"message": message,', '"message": message, "tail": str(data),')
    assert bad_reasons(edited, "awgbot.proto.errors"), "правка тела снова судится"
    extra = _FROM_WIRE.replace("        return cls(name, payload)",
                               '        raise cls("frame", {"why": "фраза"})\n        return cls(name, payload)')
    assert extra != _FROM_WIRE
    assert bad_reasons(extra, "awgbot.proto.errors"), "новое в from_wire судится как везде"


@pytest.mark.parametrize("src", [
    'class ApiError(Exception):\n    @classmethod\n    def make(cls, e):\n        return cls("failed", {"why": "фраза"})',
    'class ApiError(Exception):\n    @classmethod\n    def make(cls, e):\n        return cls("failed", e.data)',
    'class ApiError(Exception):\n    def again(self, e):\n        return type(self)(self.name, {**e.data})',
    'class RemoteError(ApiError):\n    @classmethod\n    def of(cls, error, via):\n'
    '        return cls(error.name, {**error.data, "x": "a b"}, via=via)',
], ids=lambda s: s.splitlines()[-1].strip()[:60])
def test_cls_and_type_self_are_error_constructors_inside_error_classes(src):
    """Внутри классов отказа `cls(…)` и `type(self)(…)` — конструктор отказа:
    новое там судится, а не проходит мимо."""
    assert bad_reasons(src + "\n", "awgbot.proto.errors"), src


def test_cls_outside_error_classes_is_not_a_refusal():
    src = 'class Page:\n    @classmethod\n    def of(cls, items):\n        return cls(items, {"note": "любой текст"})\n'
    assert bad_reasons(src, "awgbot.proto.types") == []
