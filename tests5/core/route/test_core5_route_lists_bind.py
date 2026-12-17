"""Привязка резолвера после рестарта (`Lists._bound` за `route.domains_put`): сроки в согласии и правило
подтверждающего взгляда за концом окна.

Часы двигает подставной хост: каждая программа взгляда (`systemctl show`, `ss`) «длится» заданное число
секунд, сон — свой шаг. Взгляд — две программы; что он видит, задаёт сценарий теста.

Цена ошибки: исправный резолвер, чей взгляд кончился за концом окна, откатывается — пользователи без DNS
на время второго рестарта, списки не приняты; ожидание без предела уводит постановку за срок класса
«скрипт» — агент получает срез, а резолвер остаётся неизвестно на каком файле; принятый по одному взгляду
экземпляр, который тут же выходит, — у всех нет DNS до следующей команды.
"""
from __future__ import annotations

from typing import Any

import pytest

from awgbot.common import timeouts
from awgbot.core.desired import Desired
from awgbot.core.os.host import Done
from awgbot.core.route.lists import (BIND_STEP_S, BIND_WAIT_S, BOUND_S, LOCK_S, LOOK_S, PEEK_S, WORK_S, Lists)
from awgbot.core.route.model import DomainList
from awgbot.proto.errors import ApiError

UNIT = "dnsmasq-awg.service"
CONF = "/etc/dnsmasq-lists/lists.conf"
P, Q = "4242", "5150"
CUT = "cut"                 # программа взгляда снята по сроку: «не узнать»
LOOKS_MAX = 12              # больше взглядов — ожидание без предела: тест падает, а не висит
LISTS = (DomainList("vpn_base", ("ozon.ru",)),)


class _Resolver:
    """Хост резолвера: файл списков в памяти, проверка и рестарт соглашаются сразу; взгляды — по сценарию.
    Элемент сценария — (кто слушает :53, сколько длится каждая программа взгляда): `P`/`Q` — главный
    процесс юнита и слушает, `None` — главный процесс есть, но не слушает, `CUT` — программа снята по
    сроку. Сценарий кончился — повторяется последний."""

    def __init__(self, *looks: tuple[str | None, float]) -> None:
        self.now = 1000.0
        self.files: dict[str, bytes] = {}
        self.looks = list(looks)
        self.started: list[float] = []          # начало каждого взгляда
        self.ended: list[float] = []            # конец каждого взгляда
        self.peek_terms: list[float] = []

    def clock(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds

    def read(self, path: str, *, limit: int) -> bytes:
        if path not in self.files:
            raise FileNotFoundError(path)
        return self.files[path]

    def write(self, path: str, data: bytes, *, mode: int) -> None:
        self.files[path] = data

    def remove(self, path: str) -> None:
        self.files.pop(path, None)

    def _look(self) -> tuple[str | None, float]:
        return self.looks[min(len(self.started) - 1, len(self.looks) - 1)]

    def run(self, argv: Any, *, timeout: float, stdin: bytes | None = None, env: Any = None,
            ok: Any = (0,)) -> Done:
        argv = list(argv)
        if argv[:2] == ["systemctl", "show"]:
            self.started.append(self.now)
            assert len(self.started) <= LOOKS_MAX, "взгляды без предела"
            self.peek_terms.append(timeout)
            who, lasts = self._look()
            self.now += lasts
            if who == CUT:
                self.ended.append(self.now)
                raise ApiError("failed", {"why": "timeout", "program": "systemctl", "detail": ""})
            return Done(0, (who or P) + "\n", "")
        if argv[0] == "ss":
            self.peek_terms.append(timeout)
            who, lasts = self._look()
            self.now += lasts
            self.ended.append(self.now)
            line = f'UNCONN 0 0 10.8.1.1:53 0.0.0.0:* users:(("dnsmasq",pid={who},fd=5))\n'
            return Done(0, line if who in (P, Q) else "", "")
        return Done(0, "", "")                   # dnsmasq --test, systemctl restart

    def after_end(self) -> int:
        """Сколько взглядов кончилось за концом окна."""
        end = self.started[0] + BIND_WAIT_S
        return sum(1 for t in self.ended if t >= end)

    def bound_for(self) -> float:
        """Сколько шло ожидание привязки: от начала первого взгляда до конца последнего."""
        return self.ended[-1] - self.started[0]


def _put(tmp_path, host: _Resolver) -> bool:
    desired = Desired(tmp_path / "desired")
    desired.open()
    lists = Lists(host, desired, conf=CONF, unit=UNIT, clock=host.clock, sleep=host.sleep)  # type: ignore[arg-type]
    try:
        return lists.put(LISTS)
    except ApiError as e:
        assert e.name == "failed", e
        return False


def test_the_budget_holds_by_the_module_constants():
    assert LOOK_S < BIND_WAIT_S, "взгляд длиннее окна: окно не успевает увидеть экземпляр дважды"
    assert BOUND_S == BIND_WAIT_S + 2 * (BIND_STEP_S + LOOK_S)
    assert LOCK_S + WORK_S <= timeouts.LOCAL_SCRIPT - 2, "замок и постановка не оставляют места ответу"


def test_a_look_that_began_in_the_window_and_ended_after_it_and_saw_the_instance_is_confirmed(tmp_path):
    host = _Resolver((None, 0.5), (None, 0.5), (P, 0.5), (P, 0.5))
    assert _put(tmp_path, host) is True, "исправный резолвер откатан из-за медленного взгляда"
    assert host.ended[2] >= host.started[0] + BIND_WAIT_S, "сценарий не довёл взгляд до конца окна"
    assert len(host.started) == 4


def test_after_the_end_of_the_window_nobody_is_a_refusal_without_another_look(tmp_path):
    host = _Resolver((None, 0.5))
    assert _put(tmp_path, host) is False
    assert len(host.started) == 3 and host.after_end() == 1, host.started


def test_a_process_that_changes_again_after_the_end_is_a_refusal_and_after_the_end_go_two_looks_at_most(tmp_path):
    host = _Resolver((None, 0.5), (None, 0.5), *[(P, 0.5), (Q, 0.5)] * 10)
    assert _put(tmp_path, host) is False
    assert host.after_end() <= 2, f"за концом окна взглядов {host.after_end()}"


@pytest.mark.parametrize("looks", [
    [(None, PEEK_S)],
    [(CUT, PEEK_S)],
    [(None, 0.3), (P, PEEK_S), *[(Q, PEEK_S), (P, PEEK_S)] * 5],
    [(None, PEEK_S), (P, PEEK_S), *[(Q, PEEK_S), (P, PEEK_S)] * 5],
], ids=["nobody", "cut", "changes-from-just-before-the-end", "changes"])
def test_the_worst_waits_stay_within_the_bound(tmp_path, looks):
    host = _Resolver(*looks)
    assert _put(tmp_path, host) is False
    assert host.bound_for() <= BOUND_S + 1e-9, f"ожидание привязки {host.bound_for():.2f} с при пределе {BOUND_S}"


@pytest.mark.parametrize("looks, ok", [
    ([(P, 0.05), (P, 0.05)], True),
    ([(P, 0.05), (None, 0.05)], False),
    ([(P, 0.05), (Q, 0.05), (Q, 0.05)], True),
    ([(P, 0.05), (Q, 0.05), (None, 0.05)], False),
], ids=["same-twice", "let-go-after-the-first", "changed-in-the-window", "never-the-same-twice"])
def test_the_instance_is_a_fact_only_by_two_looks_in_a_row_of_the_same_main_process(tmp_path, looks, ok):
    host = _Resolver(*looks)
    assert _put(tmp_path, host) is ok
    if ok:
        assert len(host.started) == len(looks), "взглядов больше, чем нужно факту"
    assert set(host.peek_terms) == {PEEK_S}, f"сроки программ взгляда: {set(host.peek_terms)}"
