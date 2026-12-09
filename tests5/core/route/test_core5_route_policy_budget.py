"""Срок операции политики маршрутизации вышел между командами `ip`: чтение `route.policy_state` отвечает тем же
отказом, что и при одной `ip`, снятой по сроку, — `failed{why: timeout, program: ip}`, а не именем `timeout`;
постановка, у которой вышел срок, по-прежнему называет недоставшее частями образа.

Часы операции двигает подставной `host.run`: каждая команда «длится» заданное число секунд.

Цена ошибки: агент читает `timeout` службы хоста как «исход не узнан, операция могла начаться» и ждёт факта
там, где у чтения начинать было нечего; одна беда под двумя именами расходится по веткам вызывающих.
"""
from __future__ import annotations

from typing import Any

import pytest

from awgbot.core.desired import Desired
from awgbot.core.os.host import Done
from awgbot.core.route.policy import APPLY_S, IP_S, READ_S, PolicyOps
from awgbot.proto.errors import ApiError
from tests5.kit.core import outcome

T = 100


class _Kernel:
    """`host.run` над ядром без правил и маршрутов: чтения `ip -j` — пустой список, правки — успех. Каждая
    команда сдвигает часы на `step`; `cut` — команду снимает сам хост по её сроку."""

    def __init__(self) -> None:
        self.now = 1000.0
        self.step = 0.0
        self.cut = False
        self.argv: list[list[str]] = []

    def clock(self) -> float:
        return self.now

    def run(self, argv: Any, *, timeout: float, stdin: bytes | None = None, env: Any = None,
            ok: Any = (0,)) -> Done:
        assert 0 < timeout <= IP_S, f"команда запущена с потолком {timeout}"
        self.argv.append(list(argv))
        self.now += self.step
        if self.cut:
            raise ApiError("failed", {"why": "timeout", "program": "ip", "detail": ""})
        return Done(code=0, out="[]" if "-j" in argv else "", err="")


@pytest.fixture()
def kernel(tmp_path):
    k = _Kernel()
    desired = Desired(tmp_path / "desired")
    desired.open()
    ops = PolicyOps(k, desired, clock=k.clock)  # type: ignore[arg-type]
    ops.rule_put(T, 0x1)
    ops.slot_put(T, 1, "awggw1", None)
    ops.slot_put(T, 2, "awggw2", None)
    return k, ops


def test_reads_that_together_outlast_the_term_answer_like_one_ip_cut_by_its_term(kernel):
    k, ops = kernel
    k.step = READ_S * 3 / 8                     # ни одна команда не выходит за свой потолок, три — за срок чтения
    before = len(k.argv)
    with pytest.raises(ApiError) as caught:
        ops.policy_state()
    assert len(k.argv) - before >= 2, "срок вышел на первой же команде — это не сумма нескольких"
    outcome.assert_refusal(caught.value, "failed", "timeout", program="ip")


def test_one_ip_cut_by_its_term_is_the_same_refusal(kernel):
    k, ops = kernel
    k.cut = True
    with pytest.raises(ApiError) as caught:
        ops.policy_state()
    outcome.assert_refusal(caught.value, "failed", "timeout", program="ip")


def test_both_causes_give_one_answer(kernel):
    k, ops = kernel
    k.step = READ_S * 3 / 8
    with pytest.raises(ApiError) as summed:
        ops.policy_state()
    k.step, k.cut = 0.0, True
    with pytest.raises(ApiError) as cut:
        ops.policy_state()
    pick = ("why", "program")
    assert (summed.value.name, {f: summed.value.data.get(f) for f in pick}) == \
           (cut.value.name, {f: cut.value.data.get(f) for f in pick})


def test_an_edit_whose_term_ran_out_names_the_missed_parts_with_the_cause(kernel):
    k, ops = kernel
    k.step = APPLY_S                            # первое же чтение постановки съедает весь её срок
    got = ops.slot_put(T, 3, "awggw1", None)
    assert got.changed is True, got
    assert got.missed, "вышедший срок постановки не назвал недоставшего"
    assert any(m.text == "timeout" for m in got.missed), got.missed
