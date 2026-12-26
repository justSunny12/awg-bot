"""Причины отказов провода — кодовые слова, а не фразы (proto/**).

Цена ошибки: фраза в `why` — текст исполнителя (с путями, данными, языком
одной стороны) в чате у человека и в письме; клиент, который ветвится по
слову, ломается от правки формулировки. Путь и имена клиента без потолка —
отказ, раздутый чужим ключом на мегабайт.
"""
import ast
import json
import re
from pathlib import Path
from typing import Annotated

import pytest

from awgbot.proto import frame
from awgbot.proto.codec import MethodCodec, decode
from awgbot.proto.errors import PATH_MAX, ApiError
from awgbot.proto.types import Max, Min, Port
from tests5.proto._kit import Color, Item

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2] / "awgbot" / "proto"
WORD = re.compile(r"[a-z][a-z0-9_]*")


def _strings(node):
    for sub in ast.walk(node):
        if isinstance(sub, ast.Constant) and isinstance(sub.value, str):
            yield sub


def _why_values(tree):
    """Все выражения, которые становятся значением `why`: ключ словаря и второй
    аргумент `invalid(...)`."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Dict):
            for k, v in zip(node.keys, node.values):
                if isinstance(k, ast.Constant) and k.value == "why":
                    yield v
        if isinstance(node, ast.Call) and getattr(node.func, "id", getattr(node.func, "attr", "")) == "invalid":
            if len(node.args) >= 2:
                yield node.args[1]                          # третий — `want`, имя класса или псевдонима


def test_every_why_in_proto_is_a_code_word():
    """Ни одного `why` с кириллицей, пробелом или текстом исключения: в причине —
    только кодовое слово, текст ОС — в отдельном поле."""
    bad = []
    for path in sorted(ROOT.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for value in _why_values(tree):
            if isinstance(value, ast.Name) and value.id == "why":
                continue                                   # параметр помощника — проверен по месту вызова
            consts = list(_strings(value))
            if not isinstance(value, ast.Constant):
                bad.append(f"{path.relative_to(ROOT)}:{value.lineno}: не литерал — {ast.unparse(value)[:60]}")
                continue
            for c in consts:
                if WORD.fullmatch(c.value) is None:
                    bad.append(f"{path.relative_to(ROOT)}:{c.lineno}: {c.value!r}")
    assert not bad, "причины не кодовым словом:\n" + "\n".join(bad)


def test_guard_sees_a_phrase():
    """Сторож сам умеет краснеть: фраза и выражение в `why` — находка."""
    tree = ast.parse('x = {"why": "нет поля"}\ny = {"why": str(e)}\nz = invalid(p, "type")\n')
    found = [ast.unparse(v) for v in _why_values(tree)]
    assert "'нет поля'" in found and "str(e)" in found and "'type'" in found


def _why(tp, wire):
    with pytest.raises(ApiError) as ei:
        decode(tp, wire)
    assert ei.value.name == "invalid"
    return ei.value.data


@pytest.mark.parametrize("tp,wire,why,want", [
    (int, "1", "type", "int"), (str, 1, "type", "str"), (bool, 1, "type", "bool"), (type(None), 1, "type", "null"),
    (list[int], {}, "type", "array"), (dict[str, int], [], "type", "object"), (Item, [], "type", "object"),
    (Color, "blue", "not_listed", None), (dict[str, int], {"\ud800": 1}, "key", None),
    (Port, 0, "shape", "Port"), (Annotated[str, Min(2)], "a", "below_min", None),
    (Annotated[str, Max(1)], "ab", "above_max", None),
    (Item, {"id": 1, "name": "a", "x": 1}, "extra_field", None), (Item, {"id": 1}, "missing_field", None),
])
def test_codec_reason_words(tp, wire, why, want):
    data = _why(tp, wire)
    assert data["why"] == why and data.get("want") == want, data


def test_method_reason_words():
    class S:
        def f(self, a: int) -> None: ...
    mc = MethodCodec(S.f)
    for wire, why in [({"a": 1, "b": 2}, "extra_arg"), ({}, "missing_arg"), ([], "type")]:
        with pytest.raises(ApiError) as ei:
            mc.decode_params(wire)
        assert ei.value.data["why"] == why


@pytest.mark.parametrize("wire,why", [
    ({"jsonrpc": "2.0", "id": 1, "method": "a.b", "params": {"@": []}}, "meta"),
    ({"jsonrpc": "2.0", "id": 1, "method": "a.b", "params": {"@": {"x": 1}}}, "meta_extra"),
    ({"jsonrpc": "2.0", "id": 1, "method": "a.b", "params": {"@": {"actor": ""}}}, "actor"),
    ({"jsonrpc": "2.0", "id": 1, "method": "a.b", "params": {"@": {"idem": ""}}}, "idem"),
    ({"jsonrpc": "2.0", "id": 1, "method": "a.b", "params": {"@": {"dl": 0}}}, "dl"),
    ({"jsonrpc": "2.0", "id": 1, "method": "a.b", "params": {"@": {"rid": "B"}}}, "rid"),
    ({"jsonrpc": "2.0", "id": 1, "method": "a.b", "params": {"@": {"fds": 99}}}, "fds"),
    (5, "message"), ({"id": 1, "method": "a.b"}, "jsonrpc"), ({"jsonrpc": "2.0", "id": "1", "method": "a.b"}, "id"),
    ({"jsonrpc": "2.0", "id": 1, "method": "a.b", "z": 1}, "request_extra"),
    ({"jsonrpc": "2.0", "id": 1, "method": "A"}, "method"),
    ({"jsonrpc": "2.0", "id": 1, "method": "a.b", "params": []}, "params"),
    ({"jsonrpc": "2.0", "id": 1}, "result_xor_error"),
    ({"jsonrpc": "2.0", "id": 1, "result": 1, "z": 1}, "response_extra"),
    ({"jsonrpc": "2.0", "id": 1, "error": 1}, "error"),
    ({"jsonrpc": "2.0", "result": 1}, "response_id"),
    ([], "batch_size"),
])
def test_frame_reason_words(wire, why):
    with pytest.raises(ApiError) as ei:
        frame.parse(json.dumps(wire).encode())
    assert ei.value.name == "frame" and ei.value.data["why"] == why, ei.value.data


def test_limit_and_internal_words():
    with pytest.raises(ApiError) as ei:
        frame.dump("x" * frame.MAX_LINE)
    assert (ei.value.name, ei.value.data["why"]) == ("limit", "line")
    with pytest.raises(ApiError) as ei:
        frame.dump({1, 2})
    assert (ei.value.name, ei.value.data["why"]) == ("internal", "not_json")


def test_path_is_bounded():
    """Путь в отказе — не длиннее 160 знаков, сколько бы ни вложил клиент."""
    deep = dict[str, dict[str, dict[str, dict[str, int]]]]
    k = "k" * 60
    data = _why(deep, {k: {k: {k: {k: "x"}}}})
    assert len(data["path"]) <= PATH_MAX == 160, (len(data["path"]), data["path"][:20])


def test_client_names_in_refusal_are_cut_to_64():
    """Имя лишнего поля, аргумента, ключа клиента — в отказе не длиннее 64."""
    long = "z" * 500
    data = _why(Item, {"id": 1, "name": "a", long: 1})
    assert data["path"] == "$." + "z" * 64
    class S:
        def f(self) -> None: ...
    with pytest.raises(ApiError) as ei:
        MethodCodec(S.f).decode_params({long: 1})
    assert ei.value.data["path"] == "$." + "z" * 64
    with pytest.raises(ApiError) as ei:
        frame.parse(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "a.b", "params": {"@": {long: 1}}}).encode())
    assert ei.value.data["key"] == "z" * 64
