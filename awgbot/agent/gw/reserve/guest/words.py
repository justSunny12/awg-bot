"""words.py — слова резерва по гостевому каналу — частям: любое слово — признак жизни резерва; `pong` — ответ на свою
пробу; `state` — что с приёмом пользователей (пересылка, эпоха голосующего, отметка отданной точки); `addr` — подсказка
адреса своего сервера; слова кандидата `q*` — голосующему о своём сервере (`h`). `ping` отвечает сам клиент.
"""
from __future__ import annotations

from awgbot.agent.gw.reserve._ctx import Parts, log
from awgbot.agent.wire.pair.guest import GwAddr, GwPong, GwState, GwWord
from awgbot.agent.wire.quorum.words import QAsk, QNeed, QPause, QRel, QState, QTake


def word_in(parts: Parts, word: GwWord) -> None:
    parts.watch.word()
    try:
        if isinstance(word, GwPong):
            parts.watch.pong(word.n)
        elif isinstance(word, GwState):
            parts.forward.state_in(word)
        elif isinstance(word, GwAddr):
            parts.srvaddr.hint(word.ip)
        elif isinstance(word, (QAsk, QTake, QRel, QNeed, QPause, QState)):
            parts.voters.word_in(word, "h")
    except Exception as e:                                # noqa: BLE001 — сбой части сессию не рвёт
        log.warning("гостевой канал: слово «%s» не разобрано частью: %s", getattr(word, "KIND", "?"), e)


__all__ = ["word_in"]
