"""api.py — внутренний договор процесса открытия (`take/proc`): `Proc`, связь с агентом `Steps`, сторона хоста
процесса `ProcHost`, запись DNS `ProcDns`, вход `Intake`.

Процесс — отдельная программа (вход `awg-bot reserve open`), один на открытие: служба хоста ставит его юнитом с
песочницей по слову агента (`zone.open_start`, класс вызывающего `open`) или классом `cli` из терминала при
неподнявшемся агенте (`awg-bot reserve open --direct`, вход из stdin). Шаги (`acts.model.OpenStepKind`) и строки
хода:
`eph` (переезд кнопкой: разовая пара X25519 в памяти, открытая часть и номер открытия — агенту; ждёт вторую строку
не дольше `K_WAIT_S`, иначе `fail{key_timeout}`) → ключ (`key{by: m | k_sealed | k_given}`: `M` из точек кворума и
ящика кворума или из кода, точки второго сервера и ящика кода — `pair.keys.api.Boxes`; `K` из пакета под `M` или
конвертом) → `journal` (база гостя по журналу — `journal.store.api.Opener.build`; иначе база из реплики или из снимка
`rep.bin`, если он новее) → `parts` (части пакета, `package.api.Seal`) → `store` (хранилище: база, настройки по таблице
пакета, кэш списков, часть интерфейса, ключ, сертификат вебхука — `zone.webhook_cert`, пул Telegram; номер
администратора по базе — нет привязки Telegram у администратора основы — `fail{no_admin}` до подъёма зоны) →
`clone_up` (`zone.take`: клоны, veth, резолвер, юнит гостя; итог — `job.wait`) → запись DNS (`record_try` —
намерение до запроса, `record_wait` — исход не известен, `record_set`, `record_fact` — факт у авторитетного сервера
не дольше `TARGET_WAIT_S`) → отметка `tg_take` (`zone.guest_put`) → `done`. Отказ — `fail{code, pre_m,
record_changed}` и код выхода 1.

Правила, которые держит процесс:
- граница `cut`: открывает по аварийному коду (`OpenData.kind == "code"`) — момент своего старта по часам этого хоста
  (`Started.at`) кладётся в строку эпохи гостя той же транзакцией сборщика (`Opener.build(…, cut=…)`); и при запуске
  агентом, и прямой формой из терминала; иначе — `None`;
- открытие по коду — держатель эпохи основы + 1 с правом записи (как в 4.2.0); переезд кнопкой — следование за
  основой её эпохой до передачи бота;
- аварийный путь (точки, код) записи без провайдера не пропускает: настройка «вручную» — `fail{dns_manual}`;
  явный отказ провайдера — `fail{dns_provider}` сразу; исход не известен — чтение авторитетного ответа до срока
  провайдера (`DnsProvider.apply_s`), появился — `record_set`, нет — `fail{record_timeout}`;
- отказ после смены записи несёт `record_changed`: агент зону не снимает и доделывает сам (удержание);
- `pre_m` — отказ раньше, чем `M` стал известен (ключ основы мне не известен: отметка `exposed` не ставится);
- `M`, `K`, токен провайдера и части пакета наружу не выходят: ни в шаги, ни в stderr, ни в аргументы; память с
  ними затирается по выходу, насколько это возможно; хранилище гостя чужим путём не становится (имена файлов — из
  белого списка таблицы пакета);
- `open_step` агенту — повтор с паузой `STEP_RETRY_S` не дольше `STEP_BUDGET_S`, затем дальше без него: итог агент
  узнает по коду завершения юнита (`zone.open_state`), «сменена ли запись» — пробой записи.

Не занимается: решением открыть (автомат `in`), окном кода и попытками (`quorum_cand`), подачей трафика и пересылкой
хвоста (агент: `zone.serve`, `zone.relay`), постановкой вебхука (гостевой экземпляр по отметке `tg_take`).

Зовут: служба хоста (юнит процесса открытия; главная функция — `Proc.run`), терминал (`awg-bot reserve open
--direct`).

Сборка (вход программы): `Proc(intake, steps, host, dns, boxes, seal, opener, clock)` — `intake: Intake`, `steps:
Steps`, `host: ProcHost`, `dns: ProcDns`, `boxes: pair.keys.api.Boxes`, `seal: package.api.Seal`, `opener:
journal.store.api.Opener`, `clock: kernel.clock.Clock` (момент старта — граница `cut`; сроки ожидания — монотонные
часы процесса).
"""
from __future__ import annotations

from typing import Protocol

from awgbot.agent.reserve.acts.model import OpenStep
from awgbot.agent.reserve.record.model import DnsConf, DnsProbed
from awgbot.agent.reserve.take.proc.model import Exit, OpenData, Started, TakeSpec
from awgbot.core.zone.model import CertHost, GuestFile, WebhookCert, ZoneNets
from awgbot.proto.types import Addr4


class Intake(Protocol):
    """Вход процесса: файл от службы хоста (прочитать и удалить) или первая строка stdin (ручной запуск); вторая
    строка — файл рядом, когда агент её передал (или следующая строка stdin), не дольше срока. Не по форме —
    `fail{input}`; ручной запуск на непустом хранилище гостя — `fail{store}` до любой записи."""

    def data(self) -> OpenData: ...

    def line(self, budget_s: float) -> str | None:
        """Вторая строка (конверт ключа, hex) не дольше `budget_s`; не пришла — `None`."""


class Steps(Protocol):
    """Ход процесса агенту: операция `reserve.open_step(oid, step)` классом клиента `open` слушателя агента; агент
    не ответил — повтор, затем дальше без него (правило шапки). Строка хода — и в stdout (ручной запуск)."""

    def started(self) -> Started: ...

    def step(self, step: OpenStep) -> None: ...


class ProcHost(Protocol):
    """Сторона хоста процесса: операции `core.zone` класса `open` (`store_mount`, `take`, `webhook_cert`,
    `guest_put(name="tg_take")`) и `job.wait` для итога `take`. Отказ — `kernel.host.HostRefused`; отказ скрипта —
    `ProcRefused(code, detail)`."""

    def store_mount(self, nets: ZoneNets, size_mb: int) -> None: ...

    def take(self, nets: ZoneNets, spec: TakeSpec) -> None:
        """Подъём клона заданием службы хоста и ожидание итога (`job.wait` до `core.zone.model.TAKE_S`)."""

    def webhook_cert(self, host: CertHost) -> WebhookCert: ...

    def guest_put(self, name: GuestFile, data: bytes) -> None:
        """Только `tg_take` (иное у класса `open` — `denied{why: class}`)."""


class ProcRefused(Exception):
    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(code)
        self.code = code
        self.detail = detail


class ProcDns(Protocol):
    """Запись DNS процессом: провайдер записи (`record.api.DnsProvider` по `conf.provider`; срок запроса 3 с,
    весь вызов не дольше 10 с) и факт у авторитетного сервера (`common/dnsauth`). Отказ провайдера —
    `record.model.DnsApiError` (`known` — явный отказ)."""

    def put(self, conf: DnsConf, ip: Addr4) -> None: ...

    def apply_s(self, conf: DnsConf) -> int: ...

    def probe(self, name: str, want: Addr4) -> DnsProbed: ...


class Proc(Protocol):
    def run(self, data: OpenData) -> Exit:
        """Открытие целиком (шаги шапки); 0 — `done`, 1 — `fail` (шаг `fail` уже сказан агенту и в stdout)."""


__all__ = ["Intake", "Proc", "ProcDns", "ProcHost", "ProcRefused", "Steps"]
