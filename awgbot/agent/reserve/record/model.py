"""model.py — типы DNS-записи имени пользователей (`record`) и провайдеров (`record/dnsapi`): настройка провайдера,
коды отказов API и чтения, объекты вызова действий автомата `record` и тела их исходов, события автомата соседям.

Запись — арбитр VPN: куда она указывает, туда идут пользователи. Отказ провайдера делится на два рода: явный отказ
(правка не принята, исход известен — ждать нечего) и «исход не известен» (провайдер мог правку принять — факт
читается у авторитетного сервера зоны до срока провайдера). Текста для человека здесь нет; текст системы (ответ
провайдера) — отдельным полем, без секретов.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal, Mapping

from awgbot.agent.reserve.model import Host
from awgbot.agent.reserve.res.model import DnsFault, Provider
from awgbot.common.dnsauth import FaultCode
from awgbot.proto.types import Addr4, Hidden, Max, Min, Moment, SysText

Secret = Annotated[str, Max(512), Hidden()]             # токен или пароль провайдера: ни в событиях, ни в отказах

# ── сроки (сетевые — со сдвигом: строго периодический запрос выглядит маячком) ─
WATCH_S: Final = 120                     # надзор записи: такт `reserve.record_watch`, сдвиг ± 40 %
PROBE_S: Final = 20                      # проба факта на шаге записи — не чаще, сдвиг ± 40 %
PROVIDER_TIMEOUT_S: Final = 3            # запрос к API провайдера (наружу ≤ 10 с; соединение — не дольше этого,
                                         # неудача соединения повторяется один раз в пределах `PROVIDER_BUDGET_S`)
PROVIDER_BUDGET_S: Final = 10            # весь вызов провайдера, с повтором
APPLY_DEFAULT_S: Final = 300             # предел ожидания факта, когда исход смены не известен, у провайдера без
                                         # своей цифры (поле `apply_s` провайдера; «вручную» — 1 800)
OWN_IP_TTL_S: Final = 600                # свой адрес — резолв не чаще (память процесса)
OWN_IP_RETRY_S: Final = 20               # не определился и прежнего нет — снова не чаще
OWN_UNKNOWN_TELL_S: Final = 120          # свой адрес не определился на шаге возврата — сказать после стольких секунд
TTL_WARN_S: Final = 300                  # TTL записи выше — предупреждение: пользователи переходят медленно
TOKEN_MAX: Final = 512


@dataclass(frozen=True)
class DnsConf:
    """Настройка провайдера записи (ключ `rsv_dns`, секрет): провайдер, имя записи, токен (DynDNS2 — пароль),
    логин и сервер обновления DynDNS2. Едет в пакете конвертом под `M` (процесс открытия резерва меняет запись им)."""
    provider: Provider
    name: Host
    token: Secret = ""
    user: Annotated[str, Max(256)] = ""
    server: Annotated[str, Max(256)] = ""


# ── провайдеры: коды отказов API ─────────────────────────────────────────────
# явный отказ (исход известен): refused — 4xx с разобранным телом (кроме 408), DuckDNS «KO», DynDNS2 badauth, nohost,
# abuse, notfqdn, badagent, !donator, numhost; no_zone — зона имени у этого токена не найдена; no_record — A-записи
# нет; many_records — A-записей несколько (оставить одну); no_server — не задан сервер обновления; not_supported —
# провайдер «вручную»; unknown_provider — провайдер не из перечня; token — токен не задан или не по форме;
# исход не известен: silent — провайдер не ответил (сеть, TLS, таймаут); server_error — 5xx, 408, 911, dnserr;
# garbled — ответ не разобран; not_ipv4 — в записи провайдера не IPv4 (чтение)
ApiFault = Literal["refused", "no_zone", "no_record", "many_records", "no_server", "not_supported",
                   "unknown_provider", "token", "silent", "server_error", "garbled", "not_ipv4"]
KNOWN: Final[frozenset[ApiFault]] = frozenset({"refused", "no_zone", "no_record", "many_records", "no_server",
                                               "not_supported", "unknown_provider", "token"})

# код ресурса экрана (`res.model.DnsFault`) по коду API и по коду чтения у авторитетного сервера (`common.dnsauth`)
API_FAULT: Final[Mapping[ApiFault, DnsFault]] = {
    "refused": "refused", "no_zone": "refused", "no_record": "refused", "many_records": "refused",
    "no_server": "refused", "not_supported": "not_supported", "unknown_provider": "unknown_provider", "token": "token",
    "silent": "silent", "server_error": "silent", "garbled": "silent", "not_ipv4": "not_ipv4"}
AUTH_FAULT: Final[Mapping[FaultCode, DnsFault]] = {
    "name": "bad_name", "no_resolver": "no_resolver", "no_zone": "no_ns", "silent": "server_silent",
    "stranger": "server_mismatch", "rcode": "server_rcode", "cut": "server_truncated", "cname": "cname"}


class DnsApiError(Exception):
    """Провайдер не сделал, о чём просили: код и текст системы (ответ провайдера, обрезанный; без токена, пароля и
    адреса с ними). `known` — явный отказ: исход известен, ждать факта нечего."""

    def __init__(self, fault: ApiFault, detail: str = "") -> None:
        super().__init__(fault)
        self.fault: ApiFault = fault
        self.detail = detail

    @property
    def known(self) -> bool:
        return self.fault in KNOWN


# почему действие записи отказано: fenced — сервер лишён кворума; following — решения пишет второй сервер; own_addr —
# свой адрес не определился; proved — адрес записи доказан для этого сервера второй стороной или шлюзами (сервер по
# новому адресу, записанный ещё прежний); busy — идёт шаг записи хода; provider — провайдер отказал (`fault`);
# token_form — токен не по форме (DynDNS2 — строка `https://логин:пароль@сервер`)
RefuseWhy = Literal["fenced", "following", "own_addr", "proved", "busy", "provider", "token_form"]


class RecordRefused(Exception):
    def __init__(self, why: RefuseWhy, fault: DnsFault | None = None, detail: str = "") -> None:
        super().__init__(why)
        self.why: RefuseWhy = why
        self.fault = fault
        self.detail = detail


# ── итоги чтений ─────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class DnsProbed:
    """Проба записи у авторитетного сервера зоны (мимо кэшей): адреса A по возрастанию и наименьший TTL (0 — записей
    в ответе нет). `fault` — не прочитано: тогда `addrs` пусты, и это «не узнать», а не «записи нет»."""
    name: Host
    addrs: Annotated[tuple[Addr4, ...], Max(16)]
    ttl: Annotated[int, Min(0)]
    at: Moment
    fault: DnsFault | None = None


@dataclass(frozen=True)
class DnsChecked:
    """Итог последней «🧪 Проверить»: прошла ли, где не прошла и почему, адреса и TTL записи, когда."""
    ok: bool
    at: Moment
    where: Literal["", "provider", "authoritative"]
    fault: DnsFault | None
    detail: SysText
    addrs: Annotated[tuple[Addr4, ...], Max(16)]
    ttl: Annotated[int, Min(0)]


@dataclass(frozen=True)
class RecordFacts:
    """Настройка записи без секретов — экрану и автоматам: имя (пусто — вместо имени адрес), провайдер, задан ли
    токен, меняет ли запись бот (`automatic`: провайдер не «вручную» и токен задан), итог проверки и последняя проба."""
    name: Host
    provider: Provider
    has_token: bool
    automatic: bool
    checked: DnsChecked | None
    probed: DnsProbed | None


# ── действия автомата `record` (`Call(…)`) и их исходы — события тому же автомату ──
PutWhy = Literal["out", "back", "in", "return", "rollback"]   # переезд, возврат, приём, «↩️ Вернуть запись», откат


@dataclass(frozen=True)
class DnsPut:
    """Сменить запись на `to` через API провайдера (`why` — чей шаг)."""
    to: Addr4
    why: PutWhy


@dataclass(frozen=True)
class DnsProbe:
    """Прочитать запись у авторитетного сервера (`want` — цель шага: факт — ровно она одна)."""
    want: Addr4 | None = None


@dataclass(frozen=True)
class OwnIp:
    """Резолвить свой адрес (собственный адрес сервера системным резолвером; адрес — как есть)."""


EV_PUT: Final = "effect:dns_put"
EV_PROBE: Final = "effect:dns_probe"
EV_OWN_IP: Final = "effect:own_ip"


@dataclass(frozen=True)
class DnsPutDone:
    """Тело `effect:dns_put`: `ok` — провайдер принял; `refused` — явный отказ; `unknown` — исход не известен (ждать
    факта до `apply_s`). Код и текст системы — без секретов."""
    to: Addr4
    why: PutWhy
    outcome: Literal["ok", "refused", "unknown"]
    fault: ApiFault | None = None
    detail: SysText = ""
    apply_s: Annotated[int, Min(0)] = APPLY_DEFAULT_S


@dataclass(frozen=True)
class OwnIpGot:
    """Тело `effect:own_ip`: имя, которое резолвили, и адрес (`None` — не определился: не «адреса нет»)."""
    host: Host
    ip: Addr4 | None


# тело `effect:dns_probe` — `DnsProbed`

# ── события автомата `record` соседям (`out`, `back`, `in`) ──────────────────
FACT: Final = "record:fact"
FAILED: Final = "record:failed"


@dataclass(frozen=True)
class RecordFact:
    """Тело `record:fact`: запись у авторитетного сервера указывает ровно на `to`."""
    to: Addr4
    at: Moment


# почему смена записи хода не удалась: provider — провайдер отказал (`fault`); manual — запись меняет человек и не
# сменил за срок; own_unknown — свой адрес не определился (возврат на себя); timeout — факт не подтвердился за срок
RecordFail = Literal["provider", "manual", "own_unknown", "timeout"]


@dataclass(frozen=True)
class RecordFailed:
    """Тело `record:failed`: код и код провайдера или чтения."""
    code: RecordFail
    fault: DnsFault | None = None


__all__ = ["API_FAULT", "APPLY_DEFAULT_S", "AUTH_FAULT", "ApiFault", "DnsApiError", "DnsChecked", "DnsConf",
           "DnsProbe", "DnsProbed", "DnsPut", "DnsPutDone", "EV_OWN_IP", "EV_PROBE", "EV_PUT", "FACT", "FAILED",
           "KNOWN", "OWN_IP_RETRY_S", "OWN_IP_TTL_S", "OWN_UNKNOWN_TELL_S", "OwnIp", "OwnIpGot", "PROBE_S",
           "PROVIDER_BUDGET_S", "PROVIDER_TIMEOUT_S", "PutWhy", "RecordFact", "RecordFacts", "RecordFail",
           "RecordFailed", "RecordRefused", "RefuseWhy", "Secret", "TOKEN_MAX", "TTL_WARN_S", "WATCH_S"]
