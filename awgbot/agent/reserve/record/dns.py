"""
dns.py — часть пакета reserve (см. __init__): запись DNS адреса для пользователей —
арбитр VPN. Настройка провайдера (`rsv_dns`: provider, name, token, user,
server), чтение и смена записи через API, факт — у авторитетного сервера
зоны, надзор за записью (указывает не сюда, а переезда не было — Т-РУ16),
собственный адрес сервера.

Провайдер «вручную» — запись меняет человек: переезд кнопкой ждёт смены,
аварийный переезд невозможен (направление «не готово» строкой).
"""
from __future__ import annotations

import contextvars
import ipaddress
import time

from awgbot.common import config, settings
from awgbot.common import backoff, livestep

from awgbot.agent.kernel.transit import Notification, ServiceError
from awgbot.proto import events as ev
import logging
from typing import Any

log = logging.getLogger("awgbot.services")

# Соседи прежнего слоя: имена ставит сборка прежнего пути при импорте — модуль их не импортирует.
_LOCK: Any = None                                   # awgbot.domain.services.reserve.state._LOCK
dnsapi: Any = None                                  # awgbot.util.dnsapi
timeutil: Any = None                                # awgbot.util.timeutil
own_host: Any = None                                # awgbot.domain.services.selfhost.own_host — в момент вызова
rn: Any = None                                      # awgbot.domain.notices.reserve — в момент вызова
ReserveDnsMixin: Any = None                         # прежний класс-примесь: собирает прежний путь

PROVIDERS: tuple[str, ...] = ("manual", "cloudflare", "duckdns", "dyndns2", "digitalplat")
PROVIDER_LABELS = {"manual": "вручную", "cloudflare": "Cloudflare", "duckdns": "DuckDNS", "dyndns2": "DynDNS2",
                   "digitalplat": "DigitalPlat"}
RECORD_WATCH_SECONDS = 120
PROVEN = "proven:"                # начало отметки надзора: запись на адресе, доказанном для этого сервера
TTL_WARN_S = 300                  # TTL записи выше — предупреждение: пользователи переходят медленно
_OWN_IP_TTL = 600
_OWN_IP_RETRY_S = 20              # свой адрес не определился и прежнего нет — резолв снова не чаще
# Свой адрес запоминается в `rsv_dns.own_last` при резолве; экран зовёт резолв без записи (False):
# чтение экрана ничего не пишет, адрес запомнит ближайший вызов с записью
_OWN_KEEP: contextvars.ContextVar[bool] = contextvars.ContextVar("rsv_own_keep", default=True)


def _ttl_known(ttl: int) -> dict:
    """TTL для `rsv_dns`: 0 — записей в ответе нет (смена записи посреди переезда, пропажа),
    а не TTL; последний известный остаётся — его гость берёт паузой перед «переподключи VPN»."""
    return {"ttl": int(ttl)} if int(ttl or 0) > 0 else {}


def reserve_dns(self) -> dict:
    d = self.rsv_get("rsv_dns")
    d.setdefault("provider", "manual")
    d["name"] = self.reserve_dns_name()
    return d

def reserve_dns_name(self) -> str:
    host = str(settings.get("app.network.server_host", config.SERVER_HOST) or "").strip().strip(".")
    try:
        ipaddress.ip_address(host)
        return ""                                        # IP — записи нет
    except ValueError:
        return host

def reserve_dns_provider(self) -> str:
    p = str(self.rsv_get("rsv_dns").get("provider") or "manual")
    return p if p in PROVIDERS else "manual"

def reserve_dns_automatic(self) -> bool:
    """Запись меняется ботом: провайдер не «вручную» и токен задан."""
    d = self.rsv_get("rsv_dns")
    return self.reserve_dns_provider() != "manual" and bool(d.get("token"))

def reserve_dns_set_provider(self, provider: str) -> dict:
    if provider not in PROVIDERS:
        raise ServiceError("Неизвестный провайдер")
    with _LOCK:
        fields = {"provider": provider, "checked_at": "", "current": "", "check_ok": None}
        if provider != self.reserve_dns_provider():
            fields.update(token="", user="", server="", token_at="")   # токен прежнего провайдера — не этому
        d = self.rsv_update("rsv_dns", **fields)
    self.reserve_pkg_mark()
    return d

def reserve_dns_set_token(self, text: str) -> dict:
    """Токен из чата: Cloudflare и DuckDNS — токен, DigitalPlat — ключ
    dp_live_…; DynDNS2 — строка https://логин:пароль@сервер/nic/update."""
    text = str(text or "").strip()
    if not text or len(text) > 512 or any(ch.isspace() for ch in text):
        raise ServiceError("Это не похоже на токен: одна строка без пробелов")
    fields: dict = {"token": text, "token_at": timeutil.now_iso(), "checked_at": "", "check_ok": None}
    if self.reserve_dns_provider() == "dyndns2":
        from urllib.parse import unquote, urlsplit
        u = urlsplit(text)
        if u.scheme != "https" or not u.hostname or not u.username:
            raise ServiceError("Для DynDNS2 нужна строка вида https://логин:пароль@сервер/nic/update")
        # в server — только схема и хост[:порт]: путь /nic/update дописывает сам провайдер (dyndns2._url);
        # логин и пароль в URL percent-кодированы («@» в логине-почте — %40, «#» и «/» в пароле) —
        # провайдеру они уходят в basic auth раскодированными, иначе отказ badauth
        fields.update(user=unquote(u.username or ""), token=unquote(u.password or ""),
                      server=f"{u.scheme}://{u.hostname}{(':' + str(u.port)) if u.port else ''}")
    with _LOCK:
        d = self.rsv_update("rsv_dns", **fields)
    self.reserve_pkg_mark()
    return d

def reserve_dns_forget_token(self) -> None:
    with _LOCK:
        self.rsv_update("rsv_dns", token="", user="", server="", token_at="", checked_at="", check_ok=None)
    self.reserve_pkg_mark()

# ── чтение и смена ──────────────────────────────────────────────────────
def reserve_dns_check(self) -> dict:
    """«🧪 Проверить»: читает запись у провайдера (токен и права) и у
    авторитетного сервера. {ok, text, ip}."""
    name = self.reserve_dns_name()
    if not name:
        return {"ok": False, "text": "Проверка невозможна: не задано доменное имя сервера", "ip": ""}
    busy = self.reserve_busy() if hasattr(self, "reserve_busy") else ""
    if busy:
        # у DuckDNS и DynDNS2 проверка — это запись: посреди переезда она вернула бы прежний адрес
        return {"ok": False, "text": f"Сейчас {busy} — проверка подождёт", "ip": ""}
    d = self.reserve_dns()
    ip, auth, ttl, why = "", [], 0, ""
    try:
        auth, ttl = dnsapi.read_authoritative_ttl(name)
    except dnsapi.DnsError as e:
        why = str(e)
    if not auth:
        self.rsv_update("rsv_dns", checked_at=timeutil.now_iso(), check_ok=False, check_why=(why or "записи нет")[:160])
        return {"ok": False, "text": f"Запись не прочитана: {why or 'у авторитетного сервера записи нет'}", "ip": ""}
    if self.reserve_dns_provider() != "manual":
        try:
            ip = dnsapi.provider_for(d).check(d)
        except dnsapi.DnsError as e:
            self.rsv_update("rsv_dns", checked_at=timeutil.now_iso(), check_ok=False, check_why=str(e)[:160])
            return {"ok": False, "text": f"Токен не даёт править запись: {e}", "ip": auth[0]}
    cur = ip or auth[0]
    self.rsv_update("rsv_dns", checked_at=timeutil.now_iso(), check_ok=True, current=cur, check_why="",
                    addrs=list(auth), ttl=int(ttl))
    warn = ""
    if len(auth) > 1:
        warn = f" ⚠️ у записи {len(auth)} адреса: {', '.join(auth)} — оставь одну A-запись"
    elif ttl > TTL_WARN_S:
        warn = f" ⚠️ TTL {ttl} с — часть пользователей перейдёт на новый адрес не раньше чем через {ttl // 60} мин, рекомендуется ≤ {TTL_WARN_S}"
    head = f"Запись {name} доступна для правки: сейчас {cur}" if ip else f"Запись {name}: сейчас {cur}"
    return {"ok": not warn, "text": head + warn, "ip": cur, "ttl": int(ttl), "addrs": list(auth)}

def reserve_dns_switch(self, ip: str) -> None:
    """Сменить запись на `ip` через API; «вручную» и отказ — ServiceError."""
    name = self.reserve_dns_name()
    if not name:
        raise ServiceError("Вместо доменного имени сервера — IP, записи нет")
    d = self.reserve_dns()
    try:
        dnsapi.provider_for(d).set(d, ip)
    except dnsapi.NotSupported:
        raise ServiceError("запись меняется вручную")
    except dnsapi.DnsError as e:
        raise ServiceError(str(e))
    self.rsv_update("rsv_dns", switched_to=ip, switched_at=timeutil.now_iso())

def reserve_dns_points_to(self, ip: str) -> bool | None:
    """Факт у авторитетного сервера: True/False; None — не прочиталось."""
    name = self.reserve_dns_name()
    if not name or not ip:
        return None
    try:
        addrs, ttl = dnsapi.read_authoritative_ttl(name)
    except dnsapi.DnsError:
        return None
    self.rsv_update("rsv_dns", current=addrs[0] if addrs else "", checked_at=timeutil.now_iso(), addrs=list(addrs),
                    **_ttl_known(ttl))
    return addrs == [ip]                                  # вторая A-запись увела бы половину пользователей мимо

def reserve_own_ip(self) -> str:
    """Собственный публичный адрес: `self_host` (или адрес для пользователей)
    через системный резолвер; IP как есть. Кэш 10 мин; последний успешный адрес
    имени — в `rsv_dns.own_last` (свой адрес меняется редко): резолв не удался —
    он, а не пусто (смена записи на себя иначе молча пропускалась бы). Неудача без
    прежнего адреса — повтор резолва не чаще раза в _OWN_IP_RETRY_S.

    Экран (`reserve_dns_screen_data`) зовёт его без записи (`_OWN_KEEP`): новый адрес
    остаётся в памяти отметкой `unkept`, и его запоминает первый же вызов с записью
    (надзор записи, зонд кворума, переезд) — из памяти или новым резолвом."""
    host = own_host()
    if not host:
        return ""
    try:
        return str(ipaddress.ip_address(host))
    except ValueError:
        pass
    keep = _OWN_KEEP.get()
    cache = self.__dict__.get("_rsv_own_ip") or {}
    unkept = str(cache.get("unkept") or "") if cache.get("host") == host else ""
    if keep and unkept:
        # адрес, который резолв экрана нашёл и не запомнил, — запомнить сейчас, как запомнил бы тот резолв
        self.rsv_update("rsv_dns", own_last=unkept, own_last_host=host)
        cache, unkept = {k: v for k, v in cache.items() if k != "unkept"}, ""
        self.__dict__["_rsv_own_ip"] = cache
    now = time.monotonic()
    if cache.get("host") == host and now - cache.get("at", 0) < (_OWN_IP_TTL if cache.get("ip") else _OWN_IP_RETRY_S):
        return str(cache.get("ip") or "")
    addrs = dnsapi.read_system(host)
    ip = addrs[0] if addrs else ""
    if ip:
        d = self.rsv_get("rsv_dns")
        if d.get("own_last") != ip or d.get("own_last_host") != host:
            if keep:
                self.rsv_update("rsv_dns", own_last=ip, own_last_host=host)
            else:
                unkept = ip
        elif not keep:
            unkept = ""                                   # запомненный совпал с новым: запоминать нечего
    else:
        d = self.rsv_get("rsv_dns")
        ip = str(cache.get("ip") or "") if cache.get("host") == host else ""
        if not ip and str(d.get("own_last_host") or "") == host:
            ip = str(d.get("own_last") or "")
        if ip:
            log.warning("резерв: %s не разрешается — свой адрес по кэшу: %s", host, ip)
    self.__dict__["_rsv_own_ip"] = {"host": host, "ip": ip, "at": now, **({"unkept": unkept} if unkept else {})}
    return ip

def reserve_peer_ip(self) -> str:
    """Адрес резерва для записи: его `self_host` из st или адрес пары."""
    peer = self.reserve_peer() or {}
    host = str(self.reserve_peer_state().get("self_host") or peer.get("host") or "").strip()
    if not host:
        return ""
    try:
        return str(ipaddress.ip_address(host))
    except ValueError:
        addrs = dnsapi.read_system(host)
        return addrs[0] if addrs else ""

# ── экран ────────────────────────────────────────────────────────────────
def reserve_dns_line_data(self) -> dict:
    """Описание записи по настройке «🌐 DNS-запись» без запросов в сеть — один
    сборщик для строки раздела без пары и карточки пары: провайдер и его
    подпись, токен, итог последней проверки (включая адреса и TTL — строка
    предупреждает о нескольких A и большом TTL, а не зеленеет)."""
    d = self.rsv_get("rsv_dns")
    p = str(d.get("provider") or "manual")
    provider = p if p in PROVIDERS else "manual"
    return {"provider": provider, "provider_label": PROVIDER_LABELS.get(provider, "вручную"),
            "has_token": bool(d.get("token")), "check_ok": d.get("check_ok"),
            "checked_at": str(d.get("checked_at") or ""), "check_why": str(d.get("check_why") or ""),
            "ttl": int(d.get("ttl") or 0), "addrs": [str(a) for a in (d.get("addrs") or [])],
            "ttl_warn": TTL_WARN_S}

def reserve_dns_screen_data(self) -> dict:
    """Экран «🌐 DNS-запись» и карточка пары: описание записи плюс имя,
    текущий адрес и свой (резолв через системный резолвер, кэш 10 мин). Ничего
    не пишет: новый свой адрес запомнит ближайший резолв с записью."""
    d = self.reserve_dns()
    token = _OWN_KEEP.set(False)
    try:
        own = self.reserve_own_ip()
    finally:
        _OWN_KEEP.reset(token)
    cur = str(d.get("current") or "")
    return {**self.reserve_dns_line_data(), "name": d["name"], "current": cur, "own_ip": own,
            "points_here": bool(cur and cur == own)}

# ── надзор ───────────────────────────────────────────────────────────────
def proven_by(addr: str, self_seen: Any, gateways: list[dict]) -> tuple[str, dict | None] | None:
    """Кто доказал, что `addr` — адрес этого сервера: `("pair", None)` — с него сервер видит второй
    сервер пары (отметка `self_seen.you`: адрес ядро взяло из пакетов на ключах пары);
    `("gateway", {id, name})` — по нему до сервера дошёл шлюз на связи (поле снимка `srv_ep` при
    открытой сессии канала: за ним рукопожатие линка слота); `None` — никто. Адрес не по форме —
    никто: отметки надзора «нет записи» и «несколько адресов» адресами не являются."""
    try:
        addr = str(ipaddress.IPv4Address(addr))
    except ValueError:
        return None
    if isinstance(self_seen, dict) and str(self_seen.get("you") or "") == addr:
        return "pair", None
    for v in gateways:
        if v.get("online") and str(v.get("srv_ep") or "") == addr:
            return "gateway", {"id": int(v["slot"]), "name": str(v.get("name") or "")}
    return None


def _record_proven(self, addr: str) -> tuple[str, dict | None] | None:
    """Доказан ли адрес записи для этого сервера (`proven_by`) — по взгляду второго сервера и
    снимкам своих шлюзов."""
    return proven_by(addr, self.rsv_get("rsv_view").get("self_seen"), self.reserve_gateway_views())


def reserve_record_watch_tick(self) -> list[Notification]:
    """Раз в 2 мин ± 40 %: запись указывает не сюда, а пользователи не у резерва —
    Т-РУ16 один раз на адрес; вернулась — отметка снята. Пока мои пользователи у
    резерва (переезд был) — молчим. Запись на адресе, по которому этот сервер видят
    второй сервер или шлюзы (сервер сменил адрес, записанный ещё прежний), — не
    «не сюда»: отметка `proven:<адрес>`, а слово — о расхождении своего адреса."""
    if not self.reserve_paired() or not self.reserve_dns_name():
        return []
    w = self.rsv_get("rsv_record_watch")
    now = time.monotonic()
    if not livestep.mono_due(w.get("mono"), now, backoff.jitter(RECORD_WATCH_SECONDS)):
        return []
    self.rsv_update("rsv_record_watch", mono=now)
    if self.reserve_away() or self.reserve_out() != "home" or self._tg_away():
        return []                                         # право отвечать у вебхука резерва — переезд был
    if self.reserve_quorum_barred() or self.reserve_following():
        # без кворума или следуя запись чужая может быть по праву (переезд по кворуму): ни
        # Т-РУ16 с «↩️ Вернуть запись», ни отметки — кворум вернётся, надзор посмотрит заново
        return []
    own = self.reserve_own_ip()
    name = self.reserve_dns_name()
    try:
        addrs, ttl = dnsapi.read_authoritative_ttl(name)
    except dnsapi.DnsError:
        return []
    if not own:
        return []
    self.rsv_update("rsv_dns", current=addrs[0] if addrs else "", checked_at=timeutil.now_iso(), addrs=list(addrs),
                    **_ttl_known(ttl))
    if not addrs:                                         # записи нет вовсе — пользователи не резолвят имя
        if w.get("told") == "missing":
            return []
        self.rsv_update("rsv_record_watch", told="missing", told_at=timeutil.now_iso())
        log.warning("резерв: записи %s у авторитетного сервера нет", name)
        self.agent.events.emit(ev.evt_reserveSwitch_dns_record_anomaly, "missing", {"record": name})
        return []
    if addrs == [own]:
        if w.get("told"):
            self.rsv_update("rsv_record_watch", told="")
        return []
    if own in addrs:                                      # свой адрес среди нескольких: вторая запись чужая
        key = "multi:" + ",".join(addrs)
        if w.get("told") == key:
            return []
        self.rsv_update("rsv_record_watch", told=key, told_at=timeutil.now_iso())
        log.warning("резерв: у записи %s несколько адресов: %s", name, ", ".join(addrs))
        self.agent.events.emit(ev.evt_reserveSwitch_dns_record_anomaly, "multiple",
                               {"record": name, "addrs": list(addrs)})
        return []
    who = self._record_proven(addrs[0])
    if who is not None:
        # запись на адресе, по которому этот сервер видят второй сервер или шлюзы, — это он сам по новому
        # адресу (записанный ещё прежний): «указывает не сюда» с возвратом на прежний не говорится
        if w.get("told") != PROVEN + addrs[0]:
            self.rsv_update("rsv_record_watch", told=PROVEN + addrs[0], told_at=timeutil.now_iso())
            log.info("резерв: запись DNS указывает на %s — этот сервер по новому адресу, возврат не предлагаю", addrs[0])
            # о расхождении своего адреса — если о нём ещё не сказано (отметка общая, второй раз не скажет)
            self.reserve_self_seen_in(addrs[0], self.reserve_peer_name(), gateway=who[1], own=own, force=True)
        return []
    if w.get("told") == addrs[0]:
        return []
    self.rsv_update("rsv_record_watch", told=addrs[0], told_at=timeutil.now_iso())
    log.warning("резерв: запись %s указывает на %s, а не сюда — переезда не было", name, addrs[0])
    # кнопка «↩️ Вернуть запись» — действие события (`do:record_back`)
    self.agent.events.emit(ev.evt_reserveSwitch_dns_record_anomaly, "foreign", {"record": name, "address": addrs[0]})
    return []

def reserve_record_return(self) -> str:
    """«↩️ Вернуть запись»: на свой адрес; пусто — ок, иначе причина. Лишённый
    кворума или следующий за резервом запись на себя не переводит: решение о
    том, где пользователи, сейчас не за ним (переезд по кворуму мог увести их
    за записью). Запись, которую надзор видел на адресе, доказанном для этого
    сервера, не трогается: «свой адрес» здесь — записанный, уже прежний."""
    if self.reserve_quorum_barred():
        return "бот без кворума"
    if self.reserve_following():
        return "бот следует за резервом"
    own = self.reserve_own_ip()
    if not own:
        return "свой адрес не определился"
    told = str(self.rsv_get("rsv_record_watch").get("told") or "")
    seen = told[len(PROVEN):] if told.startswith(PROVEN) else told
    if seen != own and self._record_proven(seen) is not None:
        # кнопка из прежнего сообщения: запись уже на адресе, по которому этот сервер видят, — возврат
        # на записанный (прежний) адрес увёл бы пользователей на мёртвый
        return "она уже указывает на этот сервер по новому адресу — сначала исправь network.self_host"
    try:
        self.reserve_dns_switch(own)
    except ServiceError as e:
        return str(e)
    self.rsv_update("rsv_record_watch", told="")
    return ""
