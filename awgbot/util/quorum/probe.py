"""probe — формат пробы и ответа кворума переехал в `awgbot/common/quorum/probe.py`;
здесь — те же объекты под прежним именем."""
from __future__ import annotations

from awgbot.common.quorum.probe import MAX_DGRAM, Q, Info, Probe, Reply
from awgbot.common.quorum.probe import _MAX_AT, _MAX_S, _int, _load  # noqa: F401

__all__ = ["MAX_DGRAM", "Q", "Info", "Probe", "Reply"]
