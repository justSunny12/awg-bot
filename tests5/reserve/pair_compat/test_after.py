"""Что перестанет работать в паре после смены своего выпуска (`Compat.after`): ровно разница матрицы до и после
действия по двум правилам — «принимающая не младше отдающей» и «одна линия».

Цена ошибки: молчание — администратор обновил один сервер через линию и узнал, что резерва нет, в день аварии;
ложная тревога на обновлении, которое как раз сводит выпуски, — тревогу перестают читать; «перестанет» о том, что не
работает уже сейчас, — лишний страх перед рядовым обновлением.
"""
from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest

from awgbot.agent.reserve.model import AfterVersion
from awgbot.proto.release import LINE, VERSION
from tests5.reserve.pair_compat import _make as M
from tests5.reserve.pair_compat._make import side, xyz

NEXT_LINE = f"{int(LINE.split('.')[0]) + 1}.0.0"

# выпуски двух линий (выпуск, его линия): свой нынешний, выпуски своей линии старше и младше, хотфикс, первый выпуск
# следующей линии и её развитие, выпуск своей линии с номером новее первого выпуска следующей (линия — не из номера)
RELEASES: list[tuple[str, str]] = sorted({
    (VERSION, LINE), (LINE, LINE), ("4.8.0", LINE), (f"{VERSION}.2", LINE), ("5.0.1", LINE), ("5.1.0", LINE),
    (NEXT_LINE, NEXT_LINE), ("6.1.0", NEXT_LINE), ("6.2.0", LINE),
})
CASES = [(p, t) for p in RELEASES for t in RELEASES]


@pytest.fixture(scope="module")
def compat() -> Any:
    return M.make().compat


def _works(src: tuple[str, str], dst: tuple[str, str]) -> bool:
    """Два правила матрицы: одна линия и принимающая не младше отдающей по X.Y.Z."""
    return src[1] == dst[1] and xyz(dst[0]) >= xyz(src[0])


def _peer(rel: tuple[str, str]):
    return side(me=False, name="Beta", version=rel[0], line=rel[1])


@pytest.mark.parametrize("peer, target", CASES, ids=[f"there-{p[0]}/{p[1]}_to-{t[0]}/{t[1]}" for p, t in CASES])
def test_what_is_named_is_exactly_what_the_matrix_switches_off(compat, peer, target):
    here = (VERSION, LINE)
    lost_out = _works(here, peer) and not _works(target, peer)
    lost_inn = _works(peer, here) and not _works(peer, target)
    got = compat.after(_peer(peer), target[0], target[1])
    if not (lost_out or lost_inn):
        assert got is None, f"ничего не выключится, а сказано: {got}"
        return
    assert isinstance(got, AfterVersion), f"выключится {('out' if lost_out else '')} {('inn' if lost_inn else '')}, а молчание"
    assert (got.out, got.inn) == (lost_out, lost_inn), f"не те направления: {got}"
    assert got.line == (peer[1] != target[1]), "причина «линии разойдутся» названа не там"
    assert got.back == (xyz(target[0]) < xyz(VERSION)), "«цель старше установленного» названа не там"
    assert (got.peer, got.version, got.line_to, got.peer_version, got.peer_line) == (
        "Beta", target[0], target[1], peer[0], peer[1]), f"данные ответа не те: {got}"


def test_crossing_the_line_while_the_peer_stays_turns_both_directions_off(compat):
    got = compat.after(_peer((VERSION, LINE)), NEXT_LINE, NEXT_LINE)
    assert got is not None and (got.out, got.inn, got.line) == (True, True, True)


def test_catching_up_with_the_peer_says_nothing(compat):
    """Второй сервер уже на новом выпуске, а этот его догоняет — чинит, а не ломает."""
    assert compat.after(_peer(("5.1.0", LINE)), "5.1.0", LINE) is None


def test_the_same_release_says_nothing(compat):
    assert compat.after(_peer((VERSION, LINE)), VERSION, LINE) is None


@pytest.mark.parametrize("peer", [None, side(me=False, version="", line=""), side(me=False, version="", line=LINE)],
                         ids=["no_pair", "unnamed", "unnamed_release"])
def test_without_the_peer_release_there_is_nothing_to_say(compat, peer):
    assert compat.after(peer, NEXT_LINE, NEXT_LINE) is None


def test_ready_ports_and_gateway_do_not_count(compat):
    """Готовность, порты и шлюз действие не меняет — их состояние на ответ не влияет."""
    plain = compat.after(_peer((VERSION, LINE)), NEXT_LINE, NEXT_LINE)
    off = compat.after(replace(_peer((VERSION, LINE)), ready=False, gw=False, ports=(51820,), gen=7),
                       NEXT_LINE, NEXT_LINE)
    assert off == plain, "неготовность второй стороны изменила ответ о смене выпуска"
