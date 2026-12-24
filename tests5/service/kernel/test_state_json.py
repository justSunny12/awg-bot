"""Шов состояния: значение ключа как JSON (`State.parsed`, `obj`, `arr`) — одно правило чтения для всех хранилищ.

Правила: `parsed` — «не узнать» (`None`) при отсутствии, пустом значении, `null` и тексте не JSON, иначе значение
как есть; `obj` и `arr` — пустые при всём, что не объект и не список. Чужой ключ — как у `get`.

Цена ошибки: битая запись роняет такт шлюза вместо «пусто»; `obj`, отдающий один словарь на два вызова, — правка
записи на месте одним вызывающим видна другому до записи; «не узнать» у журнала транзакции аплинка, ставшее «нет», —
откат не начинается.
"""
from __future__ import annotations

import pytest

from awgbot.agent.kernel.state import ForeignKeyError, State
from tests5.kit import kernel_db

KEY = "host_metrics"


@pytest.fixture
def st(tmp_path):
    kernel = kernel_db(tmp_path / "a.db")
    yield State(kernel, "st_health", owner="health", strict=True)
    kernel.close()


CASES = [
    (None, None, {}, []),
    ("", None, {}, []),
    ("null", None, {}, []),
    ("{не json", None, {}, []),
    ('{"a": [1, 2]}', {"a": [1, 2]}, {"a": [1, 2]}, []),
    ('[1, "b"]', [1, "b"], {}, [1, "b"]),
    ("42", 42, {}, []),
    ('"текст"', "текст", {}, []),
]


@pytest.mark.parametrize("stored, parsed, obj, arr", CASES,
                         ids=["absent", "empty", "null", "not-json", "object", "list", "number", "string"])
def test_a_value_is_read_as_json_by_its_rule(st, stored, parsed, obj, arr):
    if stored is not None:
        st.put(KEY, stored)
    assert st.parsed(KEY) == parsed
    assert st.obj(KEY) == obj and isinstance(st.obj(KEY), dict)
    assert st.arr(KEY) == arr and isinstance(st.arr(KEY), list)


def test_each_call_of_obj_is_a_new_dict(st):
    st.put(KEY, '{"n": 1}')
    first = st.obj(KEY)
    first["n"] = 2
    assert st.obj(KEY) == {"n": 1}, "правка ответа на месте видна следующему чтению"
    assert st.obj(KEY) is not st.obj(KEY)


@pytest.mark.parametrize("read", ["parsed", "obj", "arr"])
def test_a_key_of_another_table_is_refused_as_by_get(st, read):
    with pytest.raises(ForeignKeyError):
        getattr(st, read)("db_line")
