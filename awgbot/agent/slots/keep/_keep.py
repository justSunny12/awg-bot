"""_keep.py — копия настроек шлюза на сервере: хранение блока gwkeep_<слот>, ответ
на hello — что вернуть шлюзу и вернуть ли вообще, приём `keep`, строка карточки.

Источник правды — шлюз: сервер блок только хранит. Обратно — в трёх случаях:
новая установка того же устройства (молча — решает агент по своей чистоте),
новое устройство в слоте (вопросом), восстановление сервера из резервной копии
(`offer = restore`, вопросом, без traffic: расход живого шлюза — его). Блок
снимается вместе со слотом и переживает замену устройства (реестр слотовых ключей).
"""
from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any, Iterable

from awgbot.agent.slots import _awaited
from awgbot.agent.slots.chan.live import key, log
from awgbot.common import gwlink
from awgbot.common.gwchan import gwkeep

if TYPE_CHECKING:
    from awgbot.agent.slots.chan.ops import Chan

Rec = dict[str, Any]

KEEP = "gwkeep"


def get(c: "Chan", slot_id: int) -> Rec:
    raw = c.store.get(key(KEEP, slot_id)) or ""
    try:
        data = json.loads(raw) if raw.startswith("{") else {}
    except ValueError:
        data = {}
    return data if isinstance(data, dict) else {}


def save(c: "Chan", slot_id: int, block: Rec) -> None:
    """Блок слота — и вопрос о нём шлюзу без бота: вопрос поставлен (или сменился) — одно событие,
    снят (блок принят, предложение снято) — ждущее прочь; той же записью, что блок. Отметка
    «сказано» — сам вопрос в блоке: повтор hello с тем же вопросом молчит."""
    was = str(get(c, slot_id).get("asked") or "")
    now = str((block or {}).get("asked") or "")
    raw = json.dumps(block, ensure_ascii=False) if block else ""
    if now == was:
        c.store.put(key(KEEP, slot_id), raw)
        return
    with c.store.tx():
        c.store.put(key(KEEP, slot_id), raw)
        _awaited.withdraw(c.events, _awaited.answer_thread(slot_id, "keep"))
        gw = c.p.slots.gateway(slot_id) if now else None
        if gw is not None and _awaited.no_bot(c.p.slots.bot_off(slot_id), c.p.hooks.agent_caps(slot_id),
                                              c.p.hooks.snapshot(slot_id)):
            _awaited.say_answer(c.events, "keep", {"id": int(gw.id), "name": str(c.p.slots.display(gw))})


def device_pub(c: "Chan", slot_id: int) -> str:
    gw = c.p.slots.gateway(slot_id)
    dev = c.p.slots.device(gw.device_id) if gw is not None else None
    return dev.public_key if dev is not None else ""


def same_device(c: "Chan", slot_id: int, dev_pub: str) -> bool:
    """Блок — от устройства этого слота: ключ устройства слота или, в окне
    переезда профилей, его двойника (у одной машины тогда два ключа)."""
    if not dev_pub:
        return False
    gw = c.p.slots.gateway(slot_id)
    dev = c.p.slots.device(gw.device_id) if gw is not None and gw.device_id else None
    if dev is None:
        return False
    twin = c.p.slots.twin(dev.id)
    mate = c.p.slots.device(dev.twin_of) if dev.twin_of else None
    return dev_pub in {d.public_key for d in (dev, twin, mate) if d is not None}


def device_moved(c: "Chan", slot_id: int, old_pub: str, new_pub: str) -> None:
    """Финал переезда: слот перешёл к двойнику — блок помечается новым ключом
    той же машины (иначе следующая установка выглядела бы «другим устройством»)."""
    b = get(c, slot_id)
    if b and b.get("dev") == old_pub and new_pub:
        b["dev"] = new_pub
        save(c, slot_id, b)


def hello(c: "Chan", slot_id: int, keep_hash: str, keep_new: bool, keep_fresh: bool) -> tuple[str, Rec]:
    """Ответ на hello агента с keep1: (вид, тело) — keep_back, keep_none или
    keep_ok с отпечатком хранимого (агент сам пришлёт своё, если другое).
    Агент своё не шлёт, пока не получит этот ответ."""
    b = get(c, slot_id)
    have = gwlink.clean_hex(keep_hash, 16)
    dev = device_pub(c, slot_id)
    if b.get("items") is not None and b.get("offer") == "restore":
        if have and have == b.get("hash"):
            b.pop("offer", None); b.pop("offer_from", None); b.pop("asked", None)   # noqa: E702
            save(c, slot_id, b)
            return "keep_ok", {"hash": have}
        b["asked"] = "restore"
        save(c, slot_id, b)
        return "keep_back", {"why": "restore", "from": str(b.get("offer_from") or b.get("at") or ""),
                             "at": str(b.get("at") or ""),
                             "other": bool(b.get("dev") and dev and not same_device(c, slot_id, b["dev"])),
                             "hash": b.get("hash", ""), "items": gwkeep.clean(b.get("items"))}
    if keep_new and b.get("items") is not None:
        same = same_device(c, slot_id, str(b.get("dev") or ""))
        if same and have == b.get("hash"):
            return "keep_ok", {"hash": have}
        body = {"why": "same" if same else "device", "from": str(b.get("at") or ""),
                "at": str(b.get("at") or ""), "hash": b.get("hash", ""), "items": gwkeep.clean(b.get("items"))}
        t = gwkeep.traffic_clean(b.get("traffic"))
        if t is not None:
            body["traffic"] = t                   # расход места, а не настройка: переносится сразу
        if not (same and keep_fresh):
            b["asked"] = body["why"]
            save(c, slot_id, b)
        return "keep_back", body
    if keep_new:
        return "keep_none", {}
    return "keep_ok", {"hash": str(b.get("hash") or "")}


def keep_in(c: "Chan", slot_id: int, body: Rec) -> str:
    """Блок от агента: сохранить (got — по часам сервера, dev — ключ
    устройства слота), снять предложение. Первый блок нового устройства —
    событие резервной копии. Возвращает отпечаток сохранённого."""
    items = gwkeep.clean(body.get("items"))
    digest = gwkeep.print_(items)
    prev = get(c, slot_id)
    dev = device_pub(c, slot_id)
    traffic = gwkeep.traffic_clean(body.get("traffic")) or gwkeep.traffic_clean(prev.get("traffic"))
    sess = c.p.hooks.session(slot_id) if c.p.hooks.has("gwlink_session") else {}
    block = {"v": gwkeep.V, "hash": digest, "at": str(body.get("at") or "")[:40],
             "got": c.now_iso(), "agent": str((sess or {}).get("agent") or "")[:32],
             "dev": dev, "items": items}
    if traffic is not None:
        block["traffic"] = traffic
    save(c, slot_id, block)
    # первый блок нового устройства — событие резервной копии; самый первый блок слота
    # (агент только что получил эту возможность) — нет: устройство не менялось
    if prev.get("dev") and not same_device(c, slot_id, str(prev.get("dev") or "")) \
            and c.p.hooks.has("backup_event_mark"):
        try:
            c.p.backups.event("keep", slot=slot_id)
        except Exception as e:                    # noqa: BLE001
            log.warning("бэкап по событию keep не отмечен: %s", e)
    if prev.get("hash") != digest:
        log.info("канал линка: слот %s прислал копию настроек (%s)", slot_id, digest)
    return digest


def card(c: "Chan", slot_id: int, agent_caps: Iterable[str] | None = None, online: bool = False) -> Rec:
    """Строка карточки: {"state": saved|asked|outdated|"", "at", "asked":
    restore|device|same — чего ждёт вопрос}. «Не сохраняются» — только
    когда агент на связи и без keep1."""
    b = get(c, slot_id)
    caps = list(agent_caps if agent_caps is not None else c.p.hooks.agent_caps(slot_id))
    if online and gwkeep.CAP not in caps:
        return {"state": "outdated", "at": ""}
    if b.get("asked") or b.get("offer") == "restore":
        kind = "restore" if b.get("offer") == "restore" else str(b.get("asked") or "")
        return {"state": "asked", "at": str(b.get("at") or ""), "asked": kind}
    if b.get("at"):
        return {"state": "saved", "at": str(b["at"])}
    return {"state": "", "at": ""}
