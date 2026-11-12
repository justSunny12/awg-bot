"""_smb.py — «SMB в туннеле»: имена SMB-серверов локальных сетей шлюзов для устройств
администратора через резолвер администратора.

Агенты шлюзов присылают каналом SMB-серверы своих сетей (svc); при
включённом тумблере сервер собирает из них файл записей DNS-SD под
awg.internal для резолвера администратора — той же функцией и тем же
построчным белым списком, что шлюз-получатель у связи подсетей. Резолвер
администратора отвечает только устройствам администратора (фильтр: :53 его
адреса — набору admin4), их новые конфиги получают его DNS. Обратная зона —
подсети пользователей: по ней Mac находит домен обзора. Адреса записей —
адреса в туннеле сети слота: настоящие через туннель не открываются, а
одинаковые за разными шлюзами так видны оба.
"""
from __future__ import annotations

import hashlib
import time
from typing import TYPE_CHECKING, Any

from awgbot.agent.kernel.transit import ServiceError
from awgbot.agent.slots.chan._ports import DnsError, Gw
from awgbot.agent.slots.chan.live import SMB_APPLIED, SVC_NEIGHBOUR_STALE_S, log
from awgbot.agent.slots.model import SMB
from awgbot.common.gwchan import gwservices

if TYPE_CHECKING:
    from awgbot.agent.slots.chan.ops import Chan

Rec = dict[str, Any]


def on(c: "Chan") -> bool:
    return bool(c.p.site.smb_on())


def unavailable(c: "Chan") -> str:
    """Почему тумблер нельзя включить; пусто — можно. Нужен свой резолвер
    пользователей, поднятый резолвер администратора и фильтр снаружи: только
    файервол закрывает имена от прочих пользователей."""
    return blocker(c)[0]


def blocker(c: "Chan") -> tuple[str, str]:
    """(слова отказа, причина договора) — что мешает включить; ничего — пустые строки."""
    if not c.p.dns.resolver_installed():
        return "Нужен свой резолвер: ⚙️ → 🖥 Сервер AWG → «🔒 Свой резолвер»", "resolver"
    if not c.p.dns.admin_serving():
        return "Резолвер администратора не поднят — на сервере: awg-bot resolver admin status", "admin_dns"
    if not c.p.dns.filter_on():
        return ("Нужен фильтр снаружи: ⚙️ → 🛡 SSH-доступ → «☑️ Фильтр снаружи» — без него имена увидят все "
                "пользователи", "filter")
    return "", ""


def put(c: "Chan", turn_on: bool) -> bool:
    """Тумблер «SMB в туннеле»: включить можно только при доступности;
    файл записей — сразу (выключение снимает его). False — тумблер
    переставлен, а записи поставить или снять не вышло. Отказ — `ServiceError`
    словами, причина договора — на нём (`why`, `data`)."""
    if turn_on:
        why, reason = blocker(c)
        if why:
            e = ServiceError(why)
            setattr(e, "why", SMB)
            setattr(e, "data", {"smb": reason})
            raise e
    c.p.site.smb_set(bool(turn_on))
    return c.p.hooks.smb_sync(force=True)


def items(c: "Chan") -> list[Rec]:
    """SMB всех слотов на связи (не молчащих дольше суток), после чистки по
    подсетям слота — в адресах в туннеле его сети: одинаковые адреса за
    разными шлюзами видны оба."""
    out: list[Rec] = []
    for gw in c.p.slots.gateways():
        if not c.seen_recent(gw.id, SVC_NEIGHBOUR_STALE_S):
            continue
        own = gwservices.clean(c.services(gw.id), gw.lan_subnets, gwservices.MAX_OWN)
        out += c.p.slots.twinned(gw, own)
    return gwservices.clean(out, ["0.0.0.0/0"], gwservices.MAX_PEER)


def nets(c: "Chan") -> list[str]:
    """Подсети, по обратным зонам которых устройства администратора ищут
    домены обзора: подсети туннеля и каждый адрес устройства администратора
    (/32) — клиент AmneziaVPN на macOS ставит туннелю /32, зона подсети
    пользователей его не находит."""
    return list(c.p.dns.tunnel_nets()) + [f"{a}/32" for a in c.p.slots.ssh_allow()]


def sync(c: "Chan", force: bool = False) -> bool:
    """Поставить записи резолвера администратора через службу хоста, если они
    изменились: записи и подсети обзора — службе хоста (она собирает файл,
    проверяет резолвером и перезапускает экземпляр). Резолвера администратора
    нет — ничего. True — поставлено (или нечего ставить)."""
    if not c.p.dns.admin_installed():
        return False
    got: list[Rec] = []
    if c.smb.on() and c.p.dns.filter_on():
        got = c.p.hooks.smb_items()
    addrs = nets(c) if got else []
    feed = gwservices.feed_hash(got)[:16] if got else ""     # в файл — комментарием, по договору службы хоста до 16 знаков
    digest = hashlib.sha256(f"{feed}|{','.join(addrs)}".encode()).hexdigest()[:16] if got else "-"
    if not force and (c.store.get(SMB_APPLIED) or "") == digest:
        return True
    fail = c.smb.fail
    if not force and fail.get("digest") == digest \
            and time.monotonic() - float(fail.get("at") or 0) < c.p.site.smb_fail_pause():
        return False                                  # тот же файл только что не встал — пауза, не каждый такт
    try:
        c.p.dns.admin_records(got, addrs, feed)
    except DnsError as e:
        if fail.get("text") != str(e):
            log.warning("SMB в туннеле: записи не поставлены: %s", e)   # один раз на текст отказа
        fail.update(digest=digest, text=str(e), at=time.monotonic())
        return False
    fail.clear()
    c.store.put(SMB_APPLIED, digest)
    log.info("SMB в туннеле: записей резолвера админа — %s", len(got))
    return True


def slot(c: "Chan", gw: Gw) -> bool:
    """SMB этого слота сейчас в резолвере администратора: тумблер включён, фильтр
    снаружи включён, резолвер администратора поставлен, слот на связи (не молчит
    дольше суток) — то же условие, что у файла записей."""
    return (c.smb.on() and c.p.dns.filter_on() and c.p.dns.admin_installed()
            and c.seen_recent(gw.id, SVC_NEIGHBOUR_STALE_S))
