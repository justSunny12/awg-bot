"""_feeds.py — фиды локальной сети для шлюзов: скачивание на сервере, отпечаток, ответы шлюзов."""
from __future__ import annotations

import json
import re
import time as _time
from typing import TYPE_CHECKING, Any

from awgbot.agent.slots.chan import _acks
from awgbot.agent.slots.chan.live import (FEEDS_AT, FEEDS_CHECKED, FEEDS_MISS, FEEDS_MISS_MAX, LAN_DOMAINS_URL,
                                          LAN_GOOG_URL, LAN_ITDOG, LAN_SERVICES, LISTS, log)
from awgbot.common import gwlink

if TYPE_CHECKING:
    from awgbot.agent.slots.chan.ops import Chan

Rec = dict[str, Any]


def digest(c: "Chan") -> str:
    """Отпечаток текущих фидов без разбора всего файла на каждом такте:
    кеш по времени изменения, inode и размеру (одного mtime мало — на Linux
    две записи подряд его не различают), файл меняется раз в шесть часов."""
    stamp = c.p.host.feeds_stamp()
    if stamp is None:
        return ""
    cached = c.feeds_cache
    if cached and cached[0] == stamp:
        return cached[1]
    got: str = c.p.host.feeds().get("hash", "")
    c.feeds_cache = (stamp, got)
    return got


def update(c: "Chan", force: bool = False) -> bool:
    """Скачать фиды локальной сети для шлюзов. True — фиды сменились.

    Только если хотя бы у одного слота включено «за шлюзом — без VPN»: без
    него фиды никому не нужны, и ходить за ними — лишняя сеть. Период — тот
    же, что у своих списков сервера. Негодное (короткий фид доменов, пустые
    подсети) не заменяет прежнее: застывший список лучше пустого, а
    проверки формата на шлюзе повторятся всё равно.
    """
    if not any(g.lan_mode for g in c.p.slots.gateways()):
        return False
    now = int(_time.time())
    every = int(c.p.site.lists_refresh_hours()) * 3600
    # В state — момент СЛЕДУЮЩЕГО похода, с джиттером ±40 %: «прошло шесть
    # часов» внутри тика давало метроном с разбросом в минуты, а это семь
    # одних и тех же адресов по часам.
    # Гейт по моменту — и при 404 или коротком фиде тоже (иначе поход к
    # GitHub шёл бы каждый тик, 429 не за горами): неудача ставит повтор
    # через полчаса. Но когда фидов нет вовсе (восстановление на новом сервере:
    # файл в копию не входит, а момент в базе — в будущем), первый поход
    # идёт сразу — иначе агенты сидели бы без фидов до восьми часов.
    nxt = c.store.get(FEEDS_AT) or ""
    if not force and nxt.isdigit() and now < int(nxt) and digest(c):
        return False
    c.store.put(FEEDS_AT, str(now + int(c.p.host.jitter(every))))

    def retry_soon() -> None:
        c.store.put(FEEDS_AT, str(now + int(c.p.host.jitter(1800))))
    body, err, _code = c.p.host.fetch(LAN_DOMAINS_URL)
    if body is None or len(re.findall(r"(?m)^ipset=/", body)) < 10:
        log.warning("канал линка: фид доменов локальной сети не получен (%s)", err or "короткий")
        retry_soon()
        return False
    nets: list[str] = []
    missed: list[str] = []
    for svc in LAN_SERVICES:
        text, err, _code = c.p.host.fetch(f"{LAN_ITDOG}/Subnets/IPv4/{svc}.lst")
        if text is None:
            log.info("канал линка: подсети %s не получены (%s)", svc, err)
            missed.append(svc)
            continue
        nets += re.findall(r"(?m)^\d+\.\d+\.\d+\.\d+/\d+$", text)
    goog, err, _code = c.p.host.fetch(LAN_GOOG_URL)
    if goog is not None:
        nets += re.findall(r'"ipv4Prefix"\s*:\s*"(\d+\.\d+\.\d+\.\d+/\d+)"', goog)
    else:
        missed.append("goog")
    if not nets:
        log.warning("канал линка: подсети локальной сети не получены ни из одного источника")
        retry_soon()
        return False
    if missed and digest(c):
        # Часть источников не ответила: такой сбор — не фид. Опубликуй его —
        # и подсети сервиса, чей список не пришёл, ушли бы со шлюзов до
        # следующего похода (часы). Прежний фид остаётся, повтор — скоро. Но не
        # бессрочно: источник, пропавший навсегда (список убран, узел недоступен с
        # сервера), иначе остановил бы обновление фида целиком — после MISS_MAX
        # неполных сборов подряд неполный публикуется, повтор по обычному периоду
        miss = int(c.store.get(FEEDS_MISS) or 0) + 1
        if miss < FEEDS_MISS_MAX:
            c.store.put(FEEDS_MISS, str(miss))
            log.warning("канал линка: подсети %s не получены — прежний фид остаётся (%d из %d)", ", ".join(missed),
                        miss, FEEDS_MISS_MAX)
            retry_soon()
            return False
        log.warning("канал линка: подсети %s не получены %d раз подряд — публикую фид без них", ", ".join(missed), miss)
        missed = []                                       # дальше — как полный сбор: сверка засчитана, повтор по периоду
    c.store.put(FEEDS_MISS, "")
    nets_text = "\n".join(sorted(set(nets))) + "\n"
    got = gwlink.feeds_hash(body, nets_text)
    if got == digest(c):
        # источники ответили, фиды те же — сверка всё равно состоялась
        c.store.put(FEEDS_CHECKED, str(now))
        return False
    try:
        c.p.host.feeds_write(json.dumps({"hash": got, "domains": body, "nets": nets_text,
                                         "fetched_at": c.now_iso()}, ensure_ascii=False))
    except OSError as e:
        # запись не удалась (нет места) — это не повод обрывать блок тика
        log.warning("канал линка: фиды локальной сети не записаны: %s", e)
        retry_soon()
        return False
    if missed:
        # прежнего фида нет — неполный лучше пустого, но полный нужен скоро
        log.warning("канал линка: фиды локальной сети без подсетей %s — повтор скоро", ", ".join(missed))
        retry_soon()
        return True
    c.store.put(FEEDS_CHECKED, str(now))
    log.info("канал линка: фиды локальной сети обновлены")
    return True


def checked(c: "Chan") -> str:
    """Когда сервер последний раз удачно сверил фиды с источниками (epoch);
    пусто — ещё не сверял с этой версии."""
    return (c.store.get(FEEDS_CHECKED) or "").strip()


def lists_ack_in(c: "Chan", slot_id: int, body: Rec) -> None:
    _acks.ack_put(c, LISTS, slot_id, body)


def lists(c: "Chan", slot_id: int) -> Rec:
    """Что шлюз ответил на последнюю доставку фидов: ok, hash, at, error."""
    return _acks.ack_get(c, LISTS, slot_id)
