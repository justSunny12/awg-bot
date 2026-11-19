"""Готовые взгляды голосующего шлюза — вызовами договора (такт `gw.reserve.quorum`, ответы ответчика на пробы),
без полей тела. Перед вызовом — раздел `quorum` поставлен и задача зондов поднята (`rig.probes()`).
"""
from __future__ import annotations

from typing import Any

from . import _make as M
from ._peer import reply_to


def answer_last(rig: Any, *, e: int = M.E, r: str = "lead", to: str = M.H_RESP, addr: str = M.H_ADDR) -> bool:
    """Ответить на последнюю пробу к ответчику `to` (если она была)."""
    d = rig.dgram(addr)
    probes = d.probes(to)
    if not probes:
        return False
    d.reply(reply_to(probes[-1], e=e, r=r), (to, M.QPORT))
    return True


def see(rig: Any, *, e: int = M.E) -> None:
    """Голосующий видит свой сервер: пробы с ответами, пока взгляд не станет «вижу»."""
    rig.dgram(M.H_ADDR)
    for _ in range(8):
        rig.qtick(16)
        answer_last(rig, e=e)
        vote = rig.api.vote()
        if vote is not None and vote.view in ("see", "held"):
            return
    raise AssertionError(f"подготовка: голосующий не увидел сервер — {rig.api.vote()}")


def unseen(rig: Any) -> None:
    """Голосующий не видит свой сервер: пробы уходят, ответов нет дольше срока «нет» (`Timing().no_s` = 45 с)."""
    rig.dgram(M.H_ADDR)
    for _ in range(12):
        rig.qtick(5)
    vote = rig.api.vote()
    assert vote is not None and vote.view == "uns", f"подготовка: без ответов взгляд не «не вижу» — {vote}"
