"""
endpoint.py — часть пакета reserve (см. __init__): адреса сторон линка пары.

«Каждый помнит, где видел второго». Ядро меняет адрес пира только по пакетам,
прошедшим проверку ключами линка и PSK, поэтому адрес, с которого ядро видит
вторую сторону, — факт, а не слово второй стороны. Медленный такт резерва
читает пира линка пары у службы хоста (`iface.show`) и, если рукопожатие
свежее, а адрес отличается от строки `Endpoint` конфига линка, записывает его
туда режимом скрипта `--set-endpoint` — без переподъёма линка (ядро уже на
нём). Так у пригласившего появляется адрес принявшего (при сопряжении его в
конфиге нет), у принявшего — нынешний адрес пригласившего, и после перезагрузки
любой из сторон обе стучатся по запомненному адресу. Мимолётный адрес (пакет,
доставленный с чужого адреса раньше настоящего) не пишется: тот же адрес
должен быть виден два такта подряд и `rx` между ними расти. Что видел в прошлый
раз — поле `seen_ep` в `rsv_peer_state` (состояние, а не память процесса):
перезапуск агента между тактами счёт не обнуляет, если запись моложе двух
тактов, — это то, что ядро показало, а не выдуманная отметка; старше — счёт
заново. Имя в строке `Endpoint` (его вписал администратор) не трогается: его
разрешает awg-quick при подъёме линка. Сменился адрес, а не только порт, —
тихое событие администратору, раз на адрес.

«Где я тебя вижу»: тот же адрес без порта уходит второй стороне полем `you`
слова `st`. Приёмник сверяет его со своим записанным адресом
(`network.self_host`, без резолва и без записи при чтении): расхождение
появилось (было «совпадает», стало «не совпадает») — одно тихое событие, сам
адрес не правится. «Не совпадало с самого начала» — сервер с двумя адресами
(исходящий линка пары и адрес для пользователей законно разные): ни одного
события. Отметка — `self_seen` в `rsv_view`. То же расхождение называет и шлюз,
дошедший до сервера не по записанному адресу (снимок шлюза, слоты): событие —
вариантом, отметка «сказано» — та же, об одном адресе говорится один раз.
"""
from __future__ import annotations

import ipaddress
import logging
import re
import time
from typing import Any

from awgbot.agent.kernel.transit import Notification, ServiceError
from awgbot.common import config, settings
from awgbot.proto import events as ev

log = logging.getLogger("awgbot.services")

# Соседи прежнего слоя: имена ставит сборка прежнего пути при импорте — модуль их не импортирует.
coreclient: Any = None                              # awgbot.infra.coreclient — в момент вызова
ReserveEndpointMixin: Any = None                    # прежний класс-примесь: собирает прежний путь

HANDSHAKE_FRESH_S = 180       # рукопожатие свежее — тот же порог, что у аплинка шлюза
TICK_MAX_S = 60 + 15          # медленный такт резерва: 60 ± 15 с (runtime/scheduler/reserve)
SEEN_FRESH_S = 2 * TICK_MAX_S  # прежняя запись старше двух тактов — «подряд» уже не про неё

_ENDPOINT = re.compile(r"^\s*Endpoint\s*=\s*(\S+)", re.M)
_PUBKEY = re.compile(r"^\s*PublicKey\s*=\s*(\S+)", re.M)


def _ipv4_of(ep: str) -> str:
    """Адрес из «адрес:порт», если адрес — IPv4 и порт — число; иначе пусто (имя, IPv6, мусор)."""
    host, sep, port = str(ep or "").rpartition(":")
    if not sep or not port.isdigit() or not 0 < int(port) < 65536:
        return ""
    try:
        return str(ipaddress.IPv4Address(host))
    except ValueError:
        return ""


def conf_peer_host(conf: str) -> str:
    """Адрес второй стороны из строки `Endpoint` конфига линка пары — тот, что записало правило
    «запомнить адрес»; имя (его вписал администратор), нет строки или конфига — пусто."""
    m = _ENDPOINT.search(conf or "")
    return _ipv4_of(m.group(1)) if m else ""


def _pair_peer_now(self, pub: str) -> tuple[str, int | None, int] | None:
    """(адрес, рукопожатие, rx) пира линка пары со слов ядра; пир — по ключу из конфига, а без
    ключа — единственный. None — не прочитано (интерфейса нет, служба хоста не ответила): «не
    узнать» не превращается в «адреса нет»."""
    from awgbot.proto.errors import RemoteError
    if config.GUEST:
        return None                                       # у гостевого экземпляра линка пары и службы хоста нет
    try:
        peers = coreclient.iface().show(self._pair_env()["PAIR_IF"])
    except (RemoteError, ValueError):
        return None
    mine = [p for p in peers if p.pub == pub] if pub else list(peers)
    if len(mine) != 1:
        return None
    p = mine[0]
    return str(p.endpoint or ""), p.handshake, int(p.rx)


def reserve_endpoint_tick(self) -> list[Notification]:
    """Медленный такт: адрес второй стороны — в конфиг линка пары. Только у сопряжённой пары
    (первая сессия на новых ключах была) и не во время приглашения: в сопряжении конфиг пишут
    режимы приглашения и принятия."""
    if config.GUEST or not self.reserve_paired() or self.reserve_invite_live():
        self.__dict__.pop("_rsv_you", None)
        return []
    if not self.reserve_peer_state().get("confirmed", True):
        return []
    try:
        conf = self._pair_conf_text()
    except Exception as e:                                # noqa: BLE001 — не прочитан ≠ нет
        log.info("резерв: линк пары: конфиг не прочитан (%s) — адрес второй стороны не сверяю", e)
        return []
    if not conf:
        return []
    m = _PUBKEY.search(conf.split("[Peer]", 1)[-1])
    seen = self._pair_peer_now(m.group(1) if m else "")
    if seen is None:
        return []
    ep, hs, rx = seen
    now = time.time()
    host = _ipv4_of(ep)
    if not host or hs is None or not 0 <= now - hs <= HANDSHAKE_FRESH_S:
        self.__dict__.pop("_rsv_you", None)              # не вижу её сейчас — и в st сказать нечего
        return []
    self.__dict__["_rsv_you"] = host
    m = _ENDPOINT.search(conf)
    had = m.group(1) if m else ""
    if had == ep:
        if self.reserve_peer_state().get("seen_ep"):
            self.rsv_update("rsv_peer_state", seen_ep={})
        return []
    if had and not _ipv4_of(had):
        return []                                         # имя вписал администратор — его и держим
    prev = self.reserve_peer_state().get("seen_ep") or {}
    try:
        age, grew = now - float(prev.get("at") or 0), rx > int(prev.get("rx") or 0)
    except (TypeError, ValueError):
        age, grew = -1.0, False
    if prev.get("ep") != ep or not 0 <= age <= SEEN_FRESH_S or not grew:
        self.rsv_update("rsv_peer_state", seen_ep={"ep": ep, "at": now, "rx": rx})
        return []
    try:
        self._run_pair_script("--set-endpoint", {**self._pair_env(), "PAIR_ENDPOINT": ep})
    except ServiceError as e:
        # идёт смена ключей, служба хоста занята — следующий такт повторит с этой записи
        log.info("резерв: линк пары: адрес второй стороны %s не записан: %s", ep, e)
        self.rsv_update("rsv_peer_state", seen_ep={"ep": ep, "at": now, "rx": rx})
        return []
    log.info("резерв: линк пары: адрес второй стороны записан — %s (был %s)", ep, had or "не записан")
    moved = bool(had) and _ipv4_of(had) != host           # первая запись и смена порта — без слова
    with self.db.transaction():
        told = str(self.reserve_peer_state().get("ep_told") or "")
        self.rsv_update("rsv_peer_state", seen_ep={}, **({"ep_told": host} if moved else {}))
        if moved and told != host:
            self.agent.events.emit(ev.evt_reservePair_peer_address_changed, "",
                                   {"peer": self.reserve_peer_name(), "addr": host})
    return []


def reserve_you_st(self) -> str:
    """Поле `you` слова `st`: адрес, с которого ядро видит вторую сторону; пусто — не знаю."""
    return str(self.__dict__.get("_rsv_you") or "")


def _own_ip_recorded(self) -> str:
    """Свой записанный адрес для сверки с `you`: `network.self_host` (иначе адрес для
    пользователей), если это IP; имя `network.self_host` — по последнему его разрешению из
    состояния записи (резолва и записи здесь нет). Имя адреса для пользователей не годится:
    при переезде оно указывает на резерв. Пусто — свой адрес не известен."""
    own = str(self._own_host_or_empty() or "")
    try:
        return str(ipaddress.IPv4Address(own))
    except ValueError:
        pass
    if not own or own != str(settings.get("app.network.self_host", "") or "").strip():
        return ""
    d = self.rsv_get("rsv_dns")
    return str(d.get("own_last") or "") if str(d.get("own_last_host") or "") == own else ""


def gateway_mark(prev: dict, seen: str, own: str) -> dict | None:
    """Отметка после слова шлюза «дошёл до сервера по адресу `seen`» при собственном адресе `own`;
    `None` — говорить нечего: адрес свой, о нём уже сказано по слову второго сервера (`told`) или
    по слову шлюза при том же собственном адресе (`gw {ip, own}`). Взгляд второго сервера
    (`you`, `ok`) слово шлюза не трогает."""
    gw = prev.get("gw") if isinstance(prev.get("gw"), dict) else {}
    if seen == own or str(prev.get("told") or "") == seen or (gw.get("ip") == seen and gw.get("own") == own):
        return None
    return {**prev, "gw": {"ip": seen, "own": own}}


def reserve_self_seen_in(self, you: Any, peer_name: str, *, gateway: dict | None = None, own: str = "",
                         force: bool = False) -> None:
    """`you` из `st` второй стороны: расхождение со своим адресом появилось — одно событие.
    Отметка `self_seen {you, ok, told}`: `ok` — совпадал ли последний `you`, `told` — о каком
    адресе уже сказано. Первое `you` только запоминается: «не совпадало всегда» — не повод.
    Совпало снова — отметка сказанного снимается, новое расхождение будет сказано.

    `gateway` — то же расхождение по слову шлюза (слот `{id, name}`): он дошёл до сервера по
    адресу `you`, а собственный адрес сервера — `own` (его называют слоты). Отметка «сказано»
    общая: об адресе, названном вторым сервером, шлюзы второй раз не говорят, и наоборот; о
    шлюзе — `gw {ip, own}` рядом, один раз на адрес при том же собственном.

    `force` — расхождение значимо и без перехода «совпадало → не совпадает»: на этот адрес
    указывает запись DNS (надзор записи). Уже сказанное не повторяется и тогда."""
    if not isinstance(you, str) or not you:
        return
    try:
        you = str(ipaddress.IPv4Address(you))
    except ValueError:
        return
    prev = self.rsv_get("rsv_view").get("self_seen")
    prev = prev if isinstance(prev, dict) else {}
    if gateway is not None:
        mark = gateway_mark(prev, you, own) if own else None
        if mark is None:
            return
        tell, fields = True, {"gateway": gateway, "seen": you, "own": own}
    else:
        own = own or self._own_ip_recorded()                 # надзор записи называет свой адрес сам (он его разрешал)
        if not own:
            return
        ok = you == own
        told = "" if ok else str(prev.get("told") or "")
        gw = prev.get("gw") if isinstance(prev.get("gw"), dict) else {}
        tell = ((force or (bool(prev) and bool(prev.get("ok")))) and not ok and told != you
                and not (gw.get("ip") == you and gw.get("own") == own))
        mark = {"you": you, "ok": ok, "told": you if tell else told, **({"gw": gw} if gw else {})}
        if prev == mark:
            return
        fields = {"peer": peer_name, "seen": you, "own": own}
    with self.db.transaction():
        self.rsv_update("rsv_view", self_seen=mark)
        if tell:
            log.warning("резерв: %s видит этот сервер с %s, а свой адрес записан как %s",
                        f"шлюз {gateway.get('id')}" if gateway is not None else f"«{peer_name}»", you, own)
            if gateway is not None:
                self.agent.events.emit(ev.evt_reservePair_own_address_differs, "gateway", fields)
            else:
                self.agent.events.emit(ev.evt_reservePair_own_address_differs, "pair", fields)
