"""body.py — тело DNS-записи имени пользователей (`record.api.Record`): настройка провайдера и токена, проверка,
адреса, «↩️ Вернуть запись», вход такта надзора; действия автомата — `acts.Acts`.

Смена провайдера и токена: проверка «идёт шаг записи хода» (`RecordView.step`), запись ключа `rsv_dns` и событие
автомату — одной транзакцией с замком записи (откат снимает и ключ, и переход). «🧪 Проверить» и «↩️ Вернуть
запись» ходят в сеть вне транзакции; итог проверки пишется своей короткой транзакцией и только если настройку за это
время не сменили. Чтения (`name`, `provider`, `facts`, `envelope`, `apply_s`, `own_ip`, `peer_ip`) ничего не пишут.
"""
from __future__ import annotations

import logging
import threading
from dataclasses import replace
from typing import Final
from urllib.parse import unquote, urlsplit

from awgbot.agent.reserve.acts.model import DnsCheck
from awgbot.agent.reserve.fsm.table import Event
from awgbot.agent.reserve.fsm.views import JrnView, LeadView, RecordView
from awgbot.agent.reserve.model import Host
from awgbot.agent.reserve.record import dnsapi
from awgbot.agent.reserve.record.acts import Acts
from awgbot.agent.reserve.record.addr import Addrs
from awgbot.agent.reserve.record.model import (API_FAULT, AUTH_FAULT, TOKEN_MAX, TTL_WARN_S, WATCH_S, DnsApiError,
                                               DnsChecked, DnsConf, DnsProbe, DnsPut, OwnIp, RecordFacts,
                                               RecordRefused)
from awgbot.agent.reserve.record.parts import MACHINE, OWNER, Parts, provider_of
from awgbot.agent.reserve.record.store import PROVIDERS, Rec
from awgbot.agent.reserve.record.table_model import ProviderSet, TokenSet, WatchTick
from awgbot.agent.reserve.res.model import DnsFault, Provider
from awgbot.common.dnsauth import DnsFault as AuthFault
from awgbot.proto.types import Addr4

log = logging.getLogger("awgbot.agent.reserve")

FIELD_MAX: Final = 256                   # логин и сервер DynDNS2 (`DnsConf.user`, `DnsConf.server`)
# такт надзора `Every(WATCH_S)` со сдвигом до 40 % вперёд: соседние такты расписания — не ближе 60 % периода;
# внеочередной запуск раньше этого — «не пора» (проба не чаще расписания)
WATCH_MIN_S: Final = WATCH_S * 0.6


def parse_token(text: str, provider: Provider) -> tuple[str, str, str] | None:
    """(токен, логин, сервер) из строки чата; не по форме — `None`. DynDNS2 — `https://логин:пароль@сервер[/путь]`:
    логин и пароль в адресе процентно кодированы (`@` в логине-почте — `%40`, `#` и `/` в пароле) — провайдеру они
    уходят в basic auth раскодированными, иначе отказ `badauth`; в сервере — только схема и хост с портом (путь
    протокола дописывает провайдер). Прочие провайдеры — токен как есть, логин и сервер не трогаются (`None` в них)."""
    text = str(text or "").strip()
    if not text or len(text) > TOKEN_MAX or any(ch.isspace() for ch in text):
        return None
    if provider != "dyndns2":
        return text, "", ""
    try:
        u = urlsplit(text)
        port = u.port
    except ValueError:
        return None
    if u.scheme != "https" or not u.hostname or not u.username or not u.password:
        return None                                       # без пароля провайдер ответит только badauth
    user, token = unquote(u.username or ""), unquote(u.password or "")
    server = f"{u.scheme}://{u.hostname}{(':' + str(port)) if port else ''}"
    if len(user) > FIELD_MAX or len(server) > FIELD_MAX or len(token) > TOKEN_MAX:
        return None
    return token, user, server


class RecordBody:
    def __init__(self, parts: Parts, addrs: Addrs) -> None:
        self._p: Final = parts
        self._addrs: Final = addrs
        self._acts: Final = Acts(parts, addrs)
        self._lock: Final = threading.Lock()
        self._watch_at: float | None = None

    # ── настройка ────────────────────────────────────────────────────────────
    def name(self) -> Host:
        return self._p.name()

    def provider(self) -> Provider:
        return provider_of(self._p.store.get())

    def facts(self) -> RecordFacts:
        rec = self._p.store.get()
        code = provider_of(rec)
        return RecordFacts(name=self._p.name(), provider=code, has_token=bool(rec.token),
                           automatic=code != "manual" and bool(rec.token), checked=rec.checked,
                           probed=self._p.data().probed)

    def envelope(self) -> DnsConf | None:
        """Конверт — только когда запись меняет бот (провайдер не «вручную» и токен задан): с конвертом «вручную» или
        без токена второй сервер считал бы, что сменить запись может, брал бы пользователей по голосам и срывался на
        первом же шаге процесса открытия."""
        name = self._p.name()
        rec = self._p.store.get()
        if not name or provider_of(rec) == "manual" or not rec.token:
            return None
        return self._p.conf(rec, name)

    def apply_s(self) -> int:
        return dnsapi.apply_s(self.provider())

    def _busy(self) -> bool:
        """Идёт шаг записи хода: шаг строки автомата `record` не пуст (`RecordView.step`)."""
        return bool(self._p.engine.view(RecordView).step)

    def provider_put(self, provider: Provider) -> None:
        if provider not in PROVIDERS:
            raise RecordRefused("provider", "unknown_provider")
        with self._p.kernel.tx(immediate=True, owner=OWNER) as cur:
            if self._busy():
                raise RecordRefused("busy")
            rec = self._p.store.get()
            new = replace(rec, provider=provider, checked=None)
            if provider != provider_of(rec):              # токен прежнего провайдера — не этому
                new = replace(new, token="", user="", server="")
            self._p.store.put(new)
            self._p.engine.send(MACHINE, Event("button:dns_set_provider", ProviderSet(provider)), cur=cur)

    def token_put(self, text: str) -> None:
        with self._p.kernel.tx(immediate=True, owner=OWNER) as cur:
            rec = self._p.store.get()
            got = parse_token(text, provider_of(rec))
            if got is None:
                raise RecordRefused("token_form")
            if self._busy():
                raise RecordRefused("busy")
            token, user, server = got
            login = provider_of(rec) == "dyndns2"
            new = replace(rec, token=token, checked=None)
            if login:
                new = replace(new, user=user, server=server)
            self._p.store.put(new)
            self._p.engine.send(MACHINE, Event("button:dns_set_token", TokenSet(has_login=login)), cur=cur)

    # ── проверка ─────────────────────────────────────────────────────────────
    def _keep_checked(self, seen: Rec, checked: DnsChecked) -> None:
        def edit(rec: Rec) -> Rec | None:
            return replace(rec, checked=checked) if rec.same_conf(seen) else None
        self._p.change(edit)

    def check(self) -> DnsCheck:
        name = self._p.name()
        if not name:
            return DnsCheck(ok=False, at="", fault=None, detail="")
        if self._busy():
            # у DuckDNS и DynDNS2 проверка — это запись: посреди хода она вернула бы прежний адрес
            raise RecordRefused("busy")
        rec = self._p.store.get()
        try:
            got, ttl = self._p.auth(name)
        except AuthFault as e:
            fault = AUTH_FAULT[e.code]
            self._keep_checked(rec, DnsChecked(ok=False, at=self._p.clock.moment(), where="authoritative",
                                               fault=fault, detail=e.detail, addrs=(), ttl=0))
            return DnsCheck(ok=False, at="authoritative", fault=fault, detail=e.detail)
        addrs = tuple(Addr4(a) for a in got)
        if not addrs:                                     # у авторитетного сервера записи нет
            self._keep_checked(rec, DnsChecked(ok=False, at=self._p.clock.moment(), where="authoritative",
                                               fault="no_record", detail="", addrs=(), ttl=0))
            return DnsCheck(ok=False, at="authoritative", fault="no_record", detail="")
        code = provider_of(rec)
        if code != "manual":
            try:
                self._p.provider(code).check(self._p.conf(rec, name))
            except DnsApiError as e:
                fault = API_FAULT[e.fault]
                self._keep_checked(rec, DnsChecked(ok=False, at=self._p.clock.moment(), where="provider",
                                                   fault=fault, detail=e.detail, addrs=addrs, ttl=int(ttl)))
                return DnsCheck(ok=False, at="provider", fault=fault, detail=e.detail)
        # настройка годна, но запись у авторитетного сервера не в порядке: несколько A-записей (часть пользователей
        # уходит мимо) важнее TTL выше предела (переходят медленно); адреса и TTL — в итоге проверки
        warn: DnsFault | None = "many_records" if len(addrs) > 1 else "ttl_high" if ttl > TTL_WARN_S else None
        self._keep_checked(rec, DnsChecked(ok=warn is None, at=self._p.clock.moment(),
                                           where="" if warn is None else "authoritative", fault=warn, detail="",
                                           addrs=addrs, ttl=int(ttl)))
        if warn is not None:
            return DnsCheck(ok=False, at="authoritative", fault=warn, detail="")
        return DnsCheck(ok=True, at="", fault=None, detail="")

    # ── «↩️ Вернуть запись» ──────────────────────────────────────────────────
    def back(self) -> None:
        """Лишённый кворума или следующий за вторым сервером запись на себя не переводит: решение о том, где
        пользователи, сейчас не за ним (переезд по кворуму мог увести их за записью). Запись на адресе, по которому
        этот сервер видят вторая сторона или шлюзы, не трогается: «свой адрес» здесь — записанный, уже прежний, и
        возврат увёл бы пользователей на мёртвый. Правка — сразу, вне транзакции; принята — событие автомату."""
        if self._p.engine.view(LeadView).fenced is not None:
            raise RecordRefused("fenced")
        if self._p.engine.view(JrnView).role == "following":
            raise RecordRefused("following")
        own = self._addrs.own_ip()
        if own is None:
            raise RecordRefused("own_addr")
        probed = self._p.data().probed
        if probed is not None and probed.fault is None and len(probed.addrs) == 1:
            seen = probed.addrs[0]
            if seen != own and seen in self._addrs.proved():
                raise RecordRefused("proved")
        name = self._p.name()
        if not name:
            raise RecordRefused("provider", API_FAULT["not_supported"])
        rec = self._p.store.get()
        try:
            self._p.provider(provider_of(rec)).put(self._p.conf(rec, name), own)
        except DnsApiError as e:
            log.warning("резерв: «вернуть запись» на %s — провайдер отказал: %s", own, e.fault)
            raise RecordRefused("provider", API_FAULT[e.fault], e.detail) from None
        log.info("резерв: запись %s возвращена на %s", name, own)
        self._p.engine.send(MACHINE, Event("button:record_return"))

    # ── адреса ───────────────────────────────────────────────────────────────
    def own_ip(self) -> Addr4 | None:
        return self._addrs.own_ip()

    def peer_ip(self) -> Addr4 | None:
        return self._addrs.peer_ip()

    # ── такт и действия ──────────────────────────────────────────────────────
    def watch_tick(self) -> None:
        now = self._p.monotonic()
        with self._lock:
            due = self._watch_at is None or now - self._watch_at >= WATCH_MIN_S
            if due:
                self._watch_at = now
        self._p.engine.send(MACHINE, Event("tick:record_watch", WatchTick(due=due)))

    def execute(self, op: DnsPut | DnsProbe | OwnIp, key: str) -> Event:
        return self._acts.execute(op, key)


__all__ = ["FIELD_MAX", "RecordBody", "WATCH_MIN_S", "parse_token"]
