"""_feeds.py — фиды локальной сети по каналу и своя задача списков."""
from __future__ import annotations

import base64
import datetime as _dt
import html
import json
import os
import time
import zlib
from typing import TYPE_CHECKING, Any, Final

from awgbot.agent.gw.host.keys import log
from awgbot.agent.gw.lan.keys import (_LAN_CHANNEL_AT_KEY, _LAN_CHANNEL_CONFIRMED_KEY, _LAN_CHANNEL_HASH_KEY,
                                      _LAN_FAILS_KEY)
from awgbot.agent.kernel.transit import Notification
from awgbot.common import gwlink
from awgbot.proto import events as ev

if TYPE_CHECKING:
    from awgbot.agent.gw.lan.ops import Lan

# Своё скачивание молчит, пока канал привозит фиды: сервер обновляет их раз
# в шесть часов, запас вдвое — чтобы одна пропущенная доставка не вернула
# локальный адрес на GitHub раньше, чем канал успеет исправиться.
_LAN_CHANNEL_FRESH_S: Final = 12 * 3600
_LAN_FEED_MAX: Final = 8 * 1024 * 1024


def lists_seen_at(n: "Lan", written: str) -> str:
    """Дата для «📋 Списки · обн. …»: позднее из записи списков скриптом и
    подтверждения сервера, что фиды шлюза совпадают с его свежей сверкой.
    Без второго шлюз с каналом показывал дату последнего ИЗМЕНЕНИЯ фидов —
    неизменные источники выглядели как застывшее обновление."""
    times = n.p.times
    raw = n.p.db.get_state(_LAN_CHANNEL_CONFIRMED_KEY) or ""
    if not (raw.isdigit() and n.p.hooks.lan_feeds_applied_hash()):
        return written
    confirmed = _dt.datetime.fromtimestamp(int(raw), tz=_dt.timezone.utc)
    try:
        if written and times.elapsed(confirmed, times.parse_iso(written)) >= 0:
            return written
    except ValueError:
        pass
    return times.to_iso(confirmed)


def lan_feeds_applied_hash(n: "Lan") -> str:
    """Отпечаток фидов, применённых из канала; пусто — не применяли."""
    return (n.p.db.get_state(_LAN_CHANNEL_HASH_KEY) or "").strip()


def lan_feeds_from_channel_fresh(n: "Lan") -> bool:
    """Фиды возит канал — своя задача никуда не ходит.

    Пока сессия жива и фиды из канала однажды пришли — да: сервер обновляет
    их сам и везёт, когда они меняются; неизменные фиды — это не повод
    лезть на GitHub с локального адреса. Канал оборван — запас 12 часов от
    последнего контакта, дальше агент снова качает сам."""
    # Живая сессия — живой сервер: полуоткрытую после жёсткого ребута ВПС
    # keepalive ядра на сокете добивает за минуты, и online гаснет. Слово
    # сервера тут не мерило: в здоровой сессии он молчит (роль шлёт только
    # при смене), и «тише 12 часов» заставляло агента качать фиды самому с
    # локального адреса и затирать фиды канала.
    if n.p.hooks.channel.online and n.p.hooks.lan_feeds_applied_hash():
        return True
    raw = n.p.db.get_state(_LAN_CHANNEL_AT_KEY) or ""
    return raw.isdigit() and time.time() - int(raw) < _LAN_CHANNEL_FRESH_S


def lan_feeds_touch(n: "Lan", digest: str = "") -> None:
    """Отметка «канал подтвердил фиды»: сервер назвал тот же отпечаток или
    сессия только что закрылась — отсюда отсчитывается запас."""
    h, db = n.p.hooks, n.p.db
    if digest and digest != h.lan_feeds_applied_hash():
        return
    if h.lan_feeds_applied_hash():
        db.set_state(_LAN_CHANNEL_AT_KEY, str(int(time.time())))
        if digest:
            db.set_state(_LAN_CHANNEL_CONFIRMED_KEY, str(int(time.time())))


def apply_lan_feeds(n: "Lan", digest: str, packed_b64: str) -> dict[str, Any]:
    """Применить фиды, привезённые каналом: {ok, error}.

    Принятое — недоверенные данные с чужой машины, поэтому: потолок размера
    до и после распаковки (сжатая бомба не должна съесть память шлюза),
    сверка отпечатка с присланным, запись во временный каталог, и дальше те
    же проверки, что и для скачанного, — формат, длина, dnsmasq --test с
    откатом. Сами фиды — только данные: скрипт кладёт их в конфиги dnsmasq и
    в набор nft, ничего из них не исполняется.
    """
    g, db, files = n.p.guard, n.p.db, n.p.files
    if not g.lan_mode():
        return {"ok": False, "error": "VPN-транзит на шлюзе выключен"}
    if not files.exists(g.LAN_LISTS_SCRIPT):
        return {"ok": False, "error": "скрипта списков нет — примени конфигурацию шлюза"}
    if len(packed_b64 or "") > _LAN_FEED_MAX:
        return {"ok": False, "error": "фиды больше предела"}
    try:
        packed = base64.b64decode(packed_b64 or "", validate=True)
        d = zlib.decompressobj()
        raw = d.decompress(packed, _LAN_FEED_MAX)
        if d.unconsumed_tail:
            return {"ok": False, "error": "фиды после распаковки больше предела"}
        data = json.loads(raw.decode())
        domains, nets = str(data["domains"]), str(data["nets"])
    except (ValueError, KeyError, TypeError, zlib.error, UnicodeDecodeError) as e:
        return {"ok": False, "error": f"фиды повреждены: {e}"}
    got = gwlink.feeds_hash(domains, nets)
    if got != digest:
        return {"ok": False, "error": "отпечаток фидов не сошёлся"}
    if digest == n.p.hooks.lan_feeds_applied_hash():
        db.set_state(_LAN_CHANNEL_AT_KEY, str(int(time.time())))
        db.set_state(_LAN_CHANNEL_CONFIRMED_KEY, str(int(time.time())))
        return {"ok": True, "error": ""}
    files.makedirs(g.LAN_FEED_DIR, 0o700)
    for name, text in (("domains.lst", domains), ("nets.lst", nets)):
        files.write_atomic(os.path.join(g.LAN_FEED_DIR, name), text)
    ok, tail = g.run_lan_lists(from_dir=g.LAN_FEED_DIR)
    if not ok:
        return {"ok": False, "error": tail or "скрипт списков отказал"}
    with db.transaction():
        db.set_state(_LAN_CHANNEL_HASH_KEY, digest)
        db.set_state(_LAN_CHANNEL_AT_KEY, str(int(time.time())))
        db.set_state(_LAN_FAILS_KEY, "0")
    return {"ok": True, "error": ""}


def lan_lists_update(n: "Lan") -> list[Notification]:
    """Задача планировщика: обновить списки; два провала подряд — замечание.
    Пока фиды привозит канал — не ходит никуда: локальный адрес за фидами на
    GitHub и в Google не ходит, это и есть смысл этапа 3. Канал замолчал —
    задача сама вернётся к скачиванию."""
    h = n.p.hooks
    if not n.p.guard.lan_mode():
        return []
    if h.lan_feeds_from_channel_fresh():
        log.info("gateway: фиды локальной сети привозит канал — сам не качаю")
        return []
    ok, tail = h.lan_lists_now()
    fails = int(n.p.db.get_state(_LAN_FAILS_KEY) or 0)
    if ok:
        log.info("gateway: списки локальной сети обновлены")
        return []
    log.warning("gateway: списки локальной сети не обновились: %s", tail)
    if fails == 2:
        return [Notification(n.p.conf().admin_id,
                             "⚠️ Списки локальной сети не обновились дважды подряд: "
                             + (html.escape(tail, quote=False) or "без подробностей")
                             + "\nФиды — через аплинк; проверь "
                             "🩺 Здоровье", critical=False, kind=ev.evt_gateway_transit_lists_failed)]
    return []
