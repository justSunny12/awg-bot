"""_srvep.py — адрес сервера, по которому до него дошёл шлюз слота: подстановка в документ слота.

Сервер своего публичного адреса после его смены не знает — знает записанный
(`network.self_host`, иначе адрес для пользователей). Шлюз, дошедший до сервера по новому
адресу (подсказка второго сервера пары), называет его в снимке полем `srv_ep` — снимок
пришёл по каналу, а канал идёт внутри работающего линка: за адресом стоит рукопожатие на
ключах линка. Сервер кладёт его ключом слота и собирает документ ЭТОГО слота с ним: хост
`Endpoint` линка и зонда кворума к серверу. Так адрес попадает в конфиги шлюза обычной
доставкой и переживает его перезагрузку; записанный собственный адрес не правится.

Правила ключа `gwlink_srv_ep_<слот>` — `{ip, at, own}`:
- снимок с `srv_ep`, не равным собственному адресу сервера, — ключ кладётся; равным —
  снимается; снимок без поля (шлюз прежней версии, линк не свежий) ключ не трогает — без
  качелей при откате шлюза; свой адрес не узнать — тоже не трогает;
- `own` — записанный собственный адрес, при котором шлюз доказал свой: подстановка действует,
  пока записанный тот же. Администратор исправил собственный адрес — источник снова один:
  подстановки всех слотов снимаются сразу одной записью (`reset`, реакция настроек), а если
  правку сделали, пока процесс стоял, ключ просто перестаёт действовать. Шлюз, который до
  нового записанного адреса не дошёл, откатит линк и снова докажет свой — ключ вернётся;
- ложный адрес в снимке портит только документ слота, чей шлюз солгал;
- ключ уходит со слотом и с заменой устройства — по реестру слотовых ключей.

Слово администратору «адрес этого сервера, похоже, сменился» — у резерва: отметка
«сказано» там одна на адрес, общая с тем же наблюдением второго сервера пары.
"""
from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any, NamedTuple

from awgbot.agent.slots.chan.live import SRV_EP, key, log
from awgbot.common import srvaddr

if TYPE_CHECKING:
    from awgbot.agent.slots.chan.ops import Chan

Rec = dict[str, Any]


class Seen(NamedTuple):
    ip: str                       # где шлюз достучался до сервера
    own_ip: str                   # собственный адрес сервера адресом
    own: str                      # он же, как записан (адрес или имя)


def judge(c: "Chan", snap: Rec) -> Seen | None:
    """Что снимок говорит об адресе сервера; `None` — ничего (поля нет) или свой адрес не узнать.
    До записи снимка: имя собственного адреса разрешается в сети, под записью этого не делают."""
    ip = srvaddr.unicast(snap.get("srv_ep"))
    if not ip:
        return None
    own_ip = c.p.host.own_ip()
    if not own_ip:
        return None
    return Seen(ip, own_ip, c.p.host.own_host())


def put(c: "Chan", slot_id: int, seen: Seen, at: str) -> None:
    """Ключ слота по снимку — в той же записи, что снимок."""
    k = key(SRV_EP, slot_id)
    had = c.store.json(k, {})
    if seen.ip == seen.own_ip:
        if had:
            c.store.put(k, "")
            log.info("канал линка: шлюз %s на собственном адресе сервера — подстановка адреса снята", slot_id)
        return
    if had.get("ip") == seen.ip and had.get("own") == seen.own:
        return
    c.store.put(k, json.dumps({"ip": seen.ip, "at": at, "own": seen.own}, ensure_ascii=False))
    log.info("канал линка: шлюз %s достучался по адресу %s — документ слота на нём", slot_id, seen.ip)


def tell(c: "Chan", slot_id: int, seen: Seen) -> None:
    """Расхождение — резерву: он скажет администратору один раз на адрес (и не скажет, если о
    том же адресе уже сказал по слову второго сервера)."""
    if seen.ip == seen.own_ip:
        return
    gw = c.p.slots.gateway(slot_id)
    if gw is None:
        return
    c.p.reserve.address_seen({"id": int(gw.id), "name": str(c.p.slots.display(gw))}, seen.ip, seen.own_ip)


def host(c: "Chan", slot_id: int) -> str:
    """Адрес для `Endpoint` документа слота; пусто — подстановки нет или она доказана при другом
    записанном собственном адресе."""
    rec = c.store.json(key(SRV_EP, slot_id), {})
    ip = srvaddr.unicast(rec.get("ip"))
    return ip if ip and rec.get("own") == c.p.host.own_host() else ""


def reset(c: "Chan") -> int:
    """Собственный адрес сервера правили: подстановки, доказанные при прежнем, — прочь у всех слотов
    одной записью. Ответ — сколько снято."""
    own = c.p.host.own_host()
    n = 0
    with c.store.tx():
        for gw in c.p.slots.gateways():
            k = key(SRV_EP, gw.id)
            rec = c.store.json(k, {})
            if rec and rec.get("own") != own:
                c.store.put(k, "")
                n += 1
    if n:
        log.info("собственный адрес сервера сменился — подстановки адреса шлюзов сняты: %d", n)
    return n
