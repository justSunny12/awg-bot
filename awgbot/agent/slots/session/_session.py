"""_session.py — сессия канала слота: открыта и закрыта, последний раз на связи,
причина обрыва, возможности шлюза.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any, Iterable

from awgbot.agent.slots.chan.live import CAPS, ERROR, GWLINK_FRESH_HANDSHAKE_S, SEEN, SESSION, SNAP_REV, key, log

if TYPE_CHECKING:
    from awgbot.agent.slots.chan.ops import Chan

Rec = dict[str, Any]


def opened(c: "Chan", slot_id: int, agent: str, proto: int, caps: Iterable[str] = ()) -> None:
    agent = " ".join(str(agent or "").split())[:32]     # одна строка: state и журнал по строкам
    caps_s = ",".join(x for x in caps if x and "," not in x and " " not in x)
    now = c.now_iso()
    c.store.put(key(SESSION, slot_id), f"since={now} agent={agent} proto={int(proto)} caps={caps_s}")
    c.store.put(key(CAPS, slot_id), caps_s)              # и после разрыва
    c.store.put(key(SEEN, slot_id), now)
    c.store.put(key(ERROR, slot_id), "")
    log.info("канал линка: слот %s на связи (агент %s, proto %s)", slot_id, agent, proto)


def seen_touch(c: "Chan", slot_ids: Iterable[int]) -> None:
    """«Последний раз на связи» — правда и для живой сессии: такт канала
    (раз в ~2 минуты) переписывает время у слотов с открытой сессией И
    свежим хендшейком линка (тот же порог, что «на связи» в карточке —
    GWLINK_FRESH_HANDSHAKE_S): полуоткрытая сессия (у шлюза выдернули
    питание, RST не дошёл) живёт до снятия тактом, и без проверки
    хендшейка время «на связи» шло бы и у мёртвого шлюза. Иначе сессия,
    длящаяся неделю, свежести не прибавляла бы, а после рестарта сервера время
    было бы временем её открытия, а не остановки. Запись в базу сервера, не
    сеть: канал в простое по-прежнему молчит."""
    now = c.now_iso()
    for slot_id in slot_ids:
        gw = c.p.slots.gateway(slot_id)
        if gw is None or not c.p.hooks.session(slot_id):
            continue
        try:
            age = c.p.host.handshake_age(gw.link_if)
        except Exception:                                 # noqa: BLE001
            continue
        if age is not None and age <= GWLINK_FRESH_HANDSHAKE_S:
            c.store.put(key(SEEN, slot_id), now)


def closed(c: "Chan", slot_id: int) -> None:
    """Сессия слота закрылась. Запись о ней уже забыта (слот сняли или в нём другое
    устройство, пока она была жива) — это была сессия прежнего устройства: её конец о
    нынешнем ничего не говорит, и «был на связи» не пишется. Иначе слот, снятый при живом
    шлюзе, оставался бы «выходившим на связь без возможностей» — следующее подключение в
    тот же номер принимало бы новый шлюз за агента прежних выпусков и не начинало смену
    ключей после кода."""
    was = c.store.get(key(SESSION, slot_id)) or ""
    c.store.put(key(SESSION, slot_id), "")
    if was:
        c.store.put(key(SEEN, slot_id), c.now_iso())
    # Нумерация снимка живёт в сессии: следующая начнётся с полного.
    c.store.put(key(SNAP_REV, slot_id), "")


def agent_caps(c: "Chan", slot_id: int) -> list[str]:
    """Возможности агента слота (контракт канала) — из сессии, а без неё из
    последнего hello: по ним видно и агента ниже 3.3.0 не на связи."""
    sess = c.p.hooks.session(slot_id)
    if sess:
        return list(sess.get("caps") or [])
    return [x for x in (c.store.get(key(CAPS, slot_id)) or "").split(",") if x]


def agent_outdated(c: "Chan", slot_id: int) -> bool:
    """Агент слота ниже 3.3.0: на связь выходил, а документа конфигурации
    (возможность cfg1) не принимает — конфигурация до него не дойдёт, пока
    его не обновят (карточка — «обнови агента»). Слот, ещё не выходивший
    на связь, не устаревший: его ставит файл первого применения этого же
    сервера."""
    seen = c.store.get(key(SEEN, slot_id)) or ""
    return bool(seen or c.p.hooks.session(slot_id)) and "cfg1" not in c.p.hooks.agent_caps(slot_id)


def sessions_reset(c: "Chan") -> None:
    """Старт процесса: ни одной живой сессии быть не может — сокеты умерли
    вместе с прежним процессом. Без сброса строка сессии пережила бы
    рестарт, и карточка зажигала бы «на связи» у шлюза, который ещё не
    переподключился, — а при выключенном канале или лежащем линке врала бы
    бесконечно. Время «последний раз» не трогаем: оно правдиво."""
    for gw in c.p.slots.gateways():
        c.store.put(key(SESSION, gw.id), "")
        c.store.put(key(SNAP_REV, gw.id), "")


def note_error(c: "Chan", slot_id: int, reason: str) -> None:
    """Почему сервер оборвал сессию. Без этого «нет связи» оставалось бы без
    причины — а самая коварная из них, разошедшиеся часы, иначе не видна
    вовсе: каждое сообщение отвергается окном времени, и канал просто молчит."""
    c.store.put(key(ERROR, slot_id), f"{c.now_iso()} {reason[:200]}")


def session(c: "Chan", slot_id: int) -> Rec:
    """{'since', 'agent', 'proto', 'caps': [...]} или пусто — не на связи."""
    raw = c.store.get(key(SESSION, slot_id)) or ""
    out: Rec = {}
    for part in raw.split():
        name, _, val = part.partition("=")
        if name in ("since", "agent", "proto"):
            out[name] = val
        elif name == "caps":
            out["caps"] = [x for x in val.split(",") if x]
    if out and "caps" not in out:
        out["caps"] = []
    return out
