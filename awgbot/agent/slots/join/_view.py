"""_view.py — запись сопряжения видом договора (`JoinRec`) для текстов бота.

Запись — та же, что в хранилище (`store.py`); здесь только то, что читают тексты и клавиатуры
сообщения подключения, ограниченное полями договора. Адреса и имена хостов приходят со шлюза (имена —
уже отфильтрованные приветствием), выпуск и имя — из записи.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any, Final, cast

from awgbot.agent.slots.join.model import JoinHost, JoinMsg, JoinRec, JoinState
from awgbot.agent.slots.model import JoinKind

if TYPE_CHECKING:
    from awgbot.agent.slots.join.ops import Join

_KINDS: Final = ("new", "replace", "same")
_STATES: Final = ("waiting", "connected", "accepted", "linked", "closing")


def _cut(value: object, n: int) -> str:
    return str(value or "")[:n]


def msg_of(raw: object) -> JoinMsg | None:
    """Сообщение подключения из записи (`[чат, сообщение]`); нет или не по форме — `None`."""
    if not isinstance(raw, (list, tuple)) or len(raw) != 2:
        return None
    try:
        chat, message = int(raw[0]), int(raw[1])
    except (TypeError, ValueError):
        return None
    return JoinMsg(chat=chat, message=message) if message > 0 else None


def rec(j: "Join", st: dict[str, Any]) -> JoinRec | None:
    """Вид записи `st`; записи нет (снята, пустая) — `None`."""
    if not st or not st.get("id"):
        return None
    slot = int(st.get("slot") or 0)
    raw = st.get("hosts")
    hosts: dict[Any, Any] = raw if isinstance(raw, dict) else {}
    kind = str(st.get("kind") or "")
    state = str(st.get("state") or "")
    return JoinRec(slot=slot, join=str(st["id"]), kind=cast(JoinKind, kind if kind in _KINDS else "new"),
                   state=cast(JoinState, state if state in _STATES else "closing"), name=_cut(st.get("name"), 256),
                   version=_cut(st.get("version"), 24), kit=bool(st.get("kit")), expires=_cut(st.get("expires"), 40),
                   endpoints=[_cut(a, 64) for a in st.get("endpoints") or []],
                   hosts=[JoinHost(addr=_cut(a, 64), host=_cut(h, 63)) for a, h in hosts.items()],
                   no_bot=st.get("bot") == "off", msg=msg_of(st.get("msg")),
                   row=j.p.slots.gateway(slot) is not None)
