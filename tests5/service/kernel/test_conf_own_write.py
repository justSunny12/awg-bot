"""Своя запись настроек (`Files.put`, `Files.drop`): файл и действующее — одним захватом; снятое не действует.

Цена ошибки: две записи одного ключа без `hot` расходятся — в файле вторая, действует первая до перезапуска; ключ без
`hot`, снятый своей записью, продолжает действовать снятым.
"""
from __future__ import annotations

import threading
from typing import Any, Callable

import pytest

from awgbot.agent.kernel.conf import Files

from .test_conf import HOUR, root  # noqa: F401 — фикстура каталога частей


class _Lock:
    """Замок, который зовёт `on_free` после каждого полного отпускания (глубина возврата — ноль)."""

    def __init__(self, on_free: Callable[[], None]) -> None:
        self._lock = threading.RLock()
        self._depth = threading.local()
        self._on_free = on_free

    def __enter__(self) -> Any:
        self._lock.acquire()
        self._depth.n = getattr(self._depth, "n", 0) + 1
        return self

    def __exit__(self, *exc: object) -> None:
        self._depth.n -= 1
        top = self._depth.n == 0
        self._lock.release()
        if top:
            self._on_free()


def _files(root_dir) -> Files:
    files = Files(root_dir)
    files.declare([HOUR])
    files.accept({}, absent=[HOUR.key])
    return files


def test_two_writes_of_a_cold_key_leave_the_file_and_the_working_value_equal(root):
    files = _files(root)
    armed = threading.Event()

    def on_free() -> None:
        # первая запись отпустила замок: вторая успевает целиком, пока первая не вернулась
        if armed.is_set() and threading.current_thread() is threading.main_thread():
            armed.clear()
            other = threading.Thread(target=files.put, args=(HOUR, 2))
            other.start()
            other.join()

    files._lock = _Lock(on_free)                         # type: ignore[misc]  # noqa: SLF001
    armed.set()
    files.put(HOUR, 1)
    lying = files.files()["agent/health.yaml"][HOUR.key]
    assert files.get(HOUR) == lying, "в файле одна запись, действует другая"


def test_a_cold_key_dropped_by_an_own_write_works_on_the_default(root):
    files = _files(root)
    files.put(HOUR, 9)
    assert files.get(HOUR) == 9
    assert files.drop(HOUR) is True
    assert files.get(HOUR) == HOUR.default, "снятое своей записью действует до перезапуска"
    files.accept({HOUR.key: 7})                          # правка руками ключа без `hot` ждёт перезапуска
    assert files.get(HOUR) == HOUR.default


@pytest.mark.parametrize("text", ["- a\n- b\n", "просто текст\n", "5\n"], ids=["list", "word", "number"])
def test_a_file_whose_top_is_not_a_mapping_refuses_the_write_as_unreadable(root, text):  # noqa: F811
    """Отказ записи — `OSError`, как обещает договор: вызывающие возвращают своё действие только по нему."""
    files = _files(root)
    path = root / "agent" / "health.yaml"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(OSError, match="не словарь"):
        files.put(HOUR, 5)
    assert path.read_text(encoding="utf-8") == text, "негодный файл переписан"
