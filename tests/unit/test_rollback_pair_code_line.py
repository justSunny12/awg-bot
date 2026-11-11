"""`awg-bot rollback` при паре серверов говорит, что аварийный код резерва
сменится: возврат вычищает в возвращённой базе отметки пары, среди них ключи
кворума (`rsv_qkeys`), а бот без ящика кода на старте заводит его заново —
новое поколение мастер-ключа и новый код (Т-РУ14 в чат). Без пары — ни слова.

Цена ошибки: администратор узнаёт о смене кода только из чата и считает её
следствием атаки или сбоя; старый код, записанный вне сервера, — бесполезен
при аварии, а он об этом не знает.
"""
from __future__ import annotations

import pytest

from tests.unit.test_rollback_host_state import _paired

pytestmark = pytest.mark.unit

LINE = ("аварийный код резерва сменится при запуске: ключи кворума собираются заново — новый код придёт в чат бота, "
        "прежний больше не подходит")


def test_a_rollback_with_a_pair_says_the_emergency_code_will_change(tmp_path):
    host = _paired(tmp_path, pair=True)
    r = host.rollback()
    assert r.returncode == 0, r.stdout + r.stderr
    out = r.stdout
    assert LINE in out, out
    assert out.index("отметки пары серверов в возвращённой базе вычищены") < out.index(LINE)


def test_a_rollback_without_a_pair_says_nothing_about_the_code(tmp_path):
    host = _paired(tmp_path, pair=False)
    r = host.rollback()
    assert r.returncode == 0, r.stdout + r.stderr
    assert "аварийный код" not in r.stdout + r.stderr


def test_a_refused_strip_does_not_promise_a_new_code(tmp_path):
    host = _paired(tmp_path, pair=True)
    r = host.rollback(env={"STRIP_FAIL": "1"})
    assert r.returncode == 0, r.stdout + r.stderr
    assert "аварийный код" not in r.stdout + r.stderr
