"""Образцы модуля peers: сверка пиров без расхождений."""
from __future__ import annotations

from awgbot.agent.peers import model as m

SAMPLES = {
    "blocks_sync": 0,
    "sweep": m.Swept(gone=[], unknown=[], unread=[]),
}
