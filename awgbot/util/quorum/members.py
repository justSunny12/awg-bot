"""members — состав линии, поколение и порог переехали в
`awgbot/common/quorum/members.py`; здесь — те же объекты под прежним именем."""
from __future__ import annotations

from awgbot.common.quorum.members import (SIDES, GenWindow, Members, gateway_node, half_or_more, is_server, majority,
                                          off_reasons, parse_node, threshold)
from awgbot.common.quorum.members import _NODE  # noqa: F401

__all__ = ["SIDES", "GenWindow", "Members", "gateway_node", "half_or_more", "is_server", "majority", "off_reasons",
           "parse_node", "threshold"]
