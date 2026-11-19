"""api.py — внутренний договор DNS-записи имени пользователей (`record`) и провайдеров записи (`record/dnsapi`):
`Record`, `DnsProvider`, швы `Http` и `Resolve`.

Запись (`configs.own_host()` — имя; адрес вместо имени — записи нет) меняет основа (переезд кнопкой, возврат,
«↩️ Вернуть запись») или резерв (процесс открытия — конвертом настройки из пакета). Факт смены — не ответ API, а
чтение у авторитетного сервера зоны мимо кэшей: только общим помощником `common/dnsauth.py` (`Names.authoritative`),
своего запроса DNS у подпакета нет. Автомат `record` (тот же подпакет) ведёт шаги записи переезда, возврата и приёма,
надзор записи и «↩️ Вернуть запись»; сеть — его действиями `Call(DnsPut)`, `Call(DnsProbe)`, `Call(OwnIp)` с
исходами-событиями ему же (`effect:dns_put`, `effect:dns_probe`, `effect:own_ip`); соседям он говорит
`record:fact` и `record:failed` (`out`, `back`, `in`). Читатель не пишет: исходы проб и резолва своего адреса кладёт
в строку автомата его переход, а не чтение экрана.

Сроки наружу: запрос к провайдеру — `PROVIDER_TIMEOUT_S` (3 с), неудача соединения повторяется один раз, весь вызов
— не дольше `PROVIDER_BUDGET_S` (10 с); чтение у авторитетного сервера — 3 с на запрос, 10 с на весь поход
(`dnsauth`); резолв своего адреса — 3 с. Такт надзора `reserve.record_watch` — `Every(120)` со сдвигом 48 с; проба
факта на шаге записи — не чаще `PROBE_S` со сдвигом ± 40 % (срок строки автомата). Провайдеры — только IPv4.

Не занимается: решением, когда менять запись (автоматы `out`, `back`, `in`, `record`), правом отвечать в Telegram,
пакетом (конверт настройки кладёт `package` по `envelope()`). Удаление пары настройку не стирает (`rsv_dns` остаётся).

Зовут: автомат `record` (охраны — по `facts()`; действия — `execute`), `ops` (`dns_provider_put`, `dns_token_put`,
`dns_check`, `record_back` — после смены настройки `ops` зовёт `package.mark()`), чтения экранов (`facts`,
`own_ip`), `package` (`envelope`), `pair/compat` (ручная запись — направление «не готово»), `take` (провайдер и срок
`apply_s` для ожидания факта процесса открытия).

Сборка (`build.py` подпакета): `Record(engine, state, configs, session, slots, names, http, resolve)` — `engine:
fsm.engine.Engine` (автомат `record`, его строка — данные надзора и последних проб), `state: kernel.state.State`
(ключ `rsv_dns`, секрет), `configs` (`own_host`), `session` (последнее `st` второй стороны: её собственный адрес и
`you` — где она видит этот сервер), `slots` (`list`, `channel(slot).srv_ep` — по какому адресу до сервера дошёл шлюз на
связи), `names: common.dnsauth.Names`, `http: Http`, `resolve: Resolve`. Провайдеры — `dnsapi` по `Provider`.
"""
from __future__ import annotations

from typing import Mapping, Protocol

from awgbot.agent.reserve.acts.model import DnsCheck
from awgbot.agent.reserve.fsm.table import Event
from awgbot.agent.reserve.model import Host
from awgbot.agent.reserve.record.model import DnsConf, DnsProbe, DnsPut, OwnIp, RecordFacts
from awgbot.agent.reserve.res.model import Provider
from awgbot.proto.types import Addr4


class Http(Protocol):
    """Шов сети провайдеров: один запрос HTTPS только по IPv4 с потолком `timeout` (соединение — не дольше его,
    неудача соединения — один повтор в пределах бюджета). Ответ — (код HTTP, тело); ответа HTTP нет —
    `DnsApiError("silent")`."""

    def request(self, method: str, url: str, *, headers: Mapping[str, str], body: bytes | None, timeout: float,
                auth: tuple[str, str] | None = None) -> tuple[int, str]: ...


class Resolve(Protocol):
    """Шов системного резолвера (с его кэшем — как у пользователей): адреса IPv4 имени не дольше `timeout`; не
    разрешилось — пусто. Адрес вместо имени — он сам."""

    def __call__(self, host: str, timeout: float) -> list[str]: ...


class DnsProvider(Protocol):
    """Провайдер записи: Cloudflare (токен с правом правки DNS одной зоны; зона и запись ищутся по имени при каждом
    вызове), DuckDNS, DynDNS2 (No-IP, Dynu, OVH DynHost, deSEC и подобные; API чтения нет — чтение у авторитетного
    сервера), DigitalPlat, «вручную» (запись меняет человек: правка — `not_supported`). Отказ — `DnsApiError(fault,
    detail)`: явный отказ (`known`) против «исход не известен»; текст ответа — обрезанный, без токена."""

    id: Provider
    apply_s: int                         # предел доставки правки из API на авторитетные серверы (факт мимо кэшей)

    def read(self, conf: DnsConf) -> Addr4:
        """Нынешнее значение записи по API (DynDNS2 — у авторитетного сервера)."""

    def put(self, conf: DnsConf, ip: Addr4) -> None:
        """Сменить запись на `ip` (TTL записи не трогается, прокси Cloudflare — выключен); успех — без исключения."""

    def check(self, conf: DnsConf) -> Addr4:
        """Проверить настройку (токен и права): нынешнее значение (DuckDNS, DynDNS2 — записью того же значения)."""


class Record(Protocol):
    # ── настройка ────────────────────────────────────────────────────────────
    def name(self) -> Host:
        """Имя записи; адрес вместо имени — пусто (записи нет)."""

    def provider(self) -> Provider:
        """Провайдер; не задан или не из перечня — `manual`."""

    def facts(self) -> RecordFacts:
        """Настройка без секретов, итог проверки и последняя проба. Ничего не пишет."""

    def envelope(self) -> DnsConf | None:
        """Настройка с токеном — пакету (конвертом под `M`); записи нет (вместо имени адрес) — `None`. Секрет."""

    def provider_put(self, provider: Provider) -> None:
        """Провайдер записи; другой провайдер — токен, логин и сервер прежнего забываются; итог проверки — прочь. На
        шаге записи хода — `RecordRefused("busy")`. Ключ настройки и событие `button:dns_set_provider` автомату
        `record` — одной фиксацией (ключ пишется в транзакции перехода)."""

    def token_put(self, text: str) -> None:
        """Токен из чата: одна строка без пробелов не длиннее `TOKEN_MAX`; DynDNS2 — `https://логин:пароль@сервер`
        (логин и пароль раскодированы, в `server` — схема и хост с портом). Не по форме —
        `RecordRefused("token_form")`; на шаге записи — `RecordRefused("busy")`. Итог проверки — прочь. Ключ настройки
        и событие `button:dns_set_token` автомату `record` — одной фиксацией."""

    def check(self) -> DnsCheck:
        """«🧪 Проверить»: запись у авторитетного сервера, затем (не «вручную») у провайдера — токен и права; исход и
        адреса с TTL сохраняются. Имени нет — `ok = False` без сети. На шаге записи хода — `RecordRefused("busy")` (у
        DuckDNS и DynDNS2 проверка — это запись: посреди хода она вернула бы прежний адрес)."""

    def back(self) -> None:
        """«↩️ Вернуть запись» (кнопка события об аномалии): событие автомату `record`; запись — на свой адрес.
        Отказы `RecordRefused`: `fenced`, `following`, `own_addr`, `proved` (запись уже на адресе, по которому этот
        сервер видят второй сервер или шлюзы: возврат на записанный прежний адрес увёл бы пользователей на мёртвый),
        `provider` (с кодом). Отметка надзора при отказе остаётся."""

    # ── адреса ───────────────────────────────────────────────────────────────
    def own_ip(self) -> Addr4 | None:
        """Свой публичный адрес: собственный адрес сервера системным резолвером (адрес — как есть); резолв не чаще
        `OWN_IP_TTL_S` (не определился и прежнего нет — `OWN_IP_RETRY_S`), не удался — последний успешный из строки
        автомата. Ничего не пишет: новый адрес запоминает переход автомата по исходу `Call(OwnIp)`. `None` — не
        определился (не «адреса нет»)."""

    def peer_ip(self) -> Addr4 | None:
        """Адрес второго сервера для записи: её собственный адрес из `st` (имя — системным резолвером) или адрес
        пары. `None` — не определился."""

    # ── такт ─────────────────────────────────────────────────────────────────
    def watch_tick(self) -> None:
        """Такт `reserve.record_watch`: событие `tick:record_watch` автомату `record` (тело — «пора ли» по монотонным
        часам). Сети сам не трогает: пробу записи ставит переход действием `Call(DnsProbe)`."""

    # ── действия автомата `record` ───────────────────────────────────────────
    def execute(self, op: DnsPut | DnsProbe | OwnIp, key: str) -> Event:
        """Исполнитель `Call(…)` автомата `record` (ключ идемпотентности — `key`): `DnsPut` → `effect:dns_put`
        (`DnsPutDone`: принял, явный отказ или исход не известен со сроком `apply_s`); `DnsProbe` →
        `effect:dns_probe` (`DnsProbed`; факт — ровно одна запись `want`: вторая A-запись увела бы половину
        пользователей мимо); `OwnIp` → `effect:own_ip` (`OwnIpGot`). Не узнать — тело с кодом, а не отрицательный
        факт; секретов в теле нет."""


__all__ = ["DnsProvider", "Http", "Record", "Resolve"]
