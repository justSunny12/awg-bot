"""_acks.py — ответ шлюза на доставку (фиды, записи SMB соседей, канон своих списков):
одна форма записи у слота для всех трёх."""
from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from awgbot.agent.slots.chan.live import key
from awgbot.common import gwlink

if TYPE_CHECKING:
    from awgbot.agent.slots.chan.ops import Chan

Rec = dict[str, Any]


def ack_put(c: "Chan", name: str, slot_id: int, body: Rec) -> Rec:
    """Ответ шлюза на доставку (записи SMB, канон своих списков) — в state
    слота одним форматом: {ok, hash, n, at, error}; поля из чужого
    сообщения чистятся здесь."""
    try:
        n = int(body.get("n") or 0)
    except (TypeError, ValueError):
        n = 0
    ack = {"ok": bool(body.get("ok")), "hash": gwlink.clean_hex(body.get("hash")), "n": n,
           "at": c.now_iso(),
           "error": " ".join(str(body.get("error") or "").split())[:200]}
    c.store.put(key(name, slot_id), json.dumps(ack, ensure_ascii=False))
    return ack


def ack_get(c: "Chan", name: str, slot_id: int) -> Rec:
    """Ответ слота: JSON одного формата; не-JSON (строки выпусков ниже
    минимума) — «ответа нет»: следующая доставка перепишет."""
    raw = c.store.get(key(name, slot_id)) or ""
    if raw.startswith("{"):
        try:
            got: Rec = json.loads(raw)
            return got
        except ValueError:
            return {}
    return {}


def hello_ack_in(c: "Chan", name: str, slot_id: int, digest: str) -> None:
    """Агент назвал в hello отпечаток, совпавший с каноном: доставка не нужна,
    и это подтверждение — иначе карточка ждала бы ответа вечно (прежний ответ
    потерян или записан в старом формате). Пишется, только если записанный
    ответ о другом отпечатке."""
    if ack_get(c, name, slot_id).get("hash") != digest:
        ack_put(c, name, slot_id, {"ok": True, "hash": digest, "n": 0, "error": ""})
