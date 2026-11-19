"""api.py — внутренний договор пакета второму серверу и реплики (`package`): `Package`, `Seal`.

Основа держит у второго сервера пакет — всё, чтобы поднять её пользователей без неё: часть `vpn` (интерфейсы
параметрами из образа `peers.package_image`, адреса устройств администратора, резолверы, зона времени), настройки
`conf.agent`, `conf.bot`, `app_guest`, кэш списков `lists`, часть интерфейса `ui`, реплику базы `db` и при журнале —
отметки снимка `jrn`; `K` — под `M`, конверт настройки DNS-записи — под `M`. Пакет собирается по смене (правка вне
журнала — `mark()`, не раньше `BATCH_S`) и по сроку `reserve.pkg_minutes` со сдвигом ± 40 % — сетевой такт с
джиттером, строго периодический пакет выглядит маячком; по сроку — только если отпечаток содержимого сменился (при
журнале — части вне базы: база едет событиями). Второй сервер складывает части, сверяет заголовок с отпечатком,
кладёт пакет на диск (`reserve/guest.pkg`, 0600; опора приёма после смерти основы — читает процесс открытия) и
отвечает `pkg_ok` / `pkg_bad`.

Реплика — согласованный снимок базы (`Kernel.copy_to`) в отдельном файле, очищенный циклом по реестру владения:
таблицы `replica.pkg = "out"` стёрты, истории стёрты, колонки класса «секрет» обнулены, колонки `trim` — значением
реестра, строки не из `rows` и ключи состояния вне `replica = "in"` — прочь; рукописного перечня таблиц нет. Сторож
реплики — тот же цикл (`assert_clean`). Часть `ui` — непрозрачный дескриптор `channels.telegram.ui_export("menus")`:
резерв её не разбирает, не сужает и не пишет в свою базу; бот не ответил на выгрузку — прежняя часть, её нет — поля
нет.

Не занимается: решением, когда переезд начинается и что делать при отказе (автомат `out`), сменой ключей пары
(`pair/keys`), журналом (`journal`), приёмом пакета процессом открытия (`take/proc` — по `Seal`), слиянием возврата
(`backups.merge_return`).

Зовут: автомат `out` (действие `Call(PkgBuild)`, события `pkg:ok`, `pkg:bad`), такт `reserve.package` (`due`, `build`,
`send`), сессия (слова `pkg`, `pkg_ok`, `pkg_bad` → `word_in`; часть `st.pkg` → `st_part`), `ops` (`mark` после смены
настроек DNS-записи и готовности; ресурс `reserve.package`), `pair/compat` (свежесть пакета второй стороны), `take`
(`received`), гостевой экземпляр (снимок базы на диск зоны — `replica`, `Seal.snapshot_seal`).

Сборка (`build.py` подпакета): `Package(kernel, registry, keys, session, journal, record, engine, peers, devices,
resolver, telegram, health, conf)` — `kernel: kernel.db.Kernel` (`copy_to`, `on_commit`: коммит вида «данные» без
захвата журнала — отметка правки), `registry: proto.owners.Registry`, `keys: Keys`, `session: Session`, `journal:
journal.store.api.JournalStore` (отметки снимка, `durable`, номер пачек), `record: record.api.Record` (конверт DNS),
`engine: fsm.engine.Engine` (события автомату `out`), `peers` (`package_image`), `devices` (`admin_addresses`),
`resolver` (`admin`), `telegram` (`ui_export`), `health` (`memory`), `conf: kernel.conf.Files` (файлы каталогов частей
для `conf.*`, `app_guest`). Каталог данных агента — `reserve/` (`guest.pkg`).
"""
from __future__ import annotations

from typing import Mapping, Protocol

from awgbot.agent.reserve.fsm.table import Event
from awgbot.agent.reserve.journal.store.model import SnapMarks
from awgbot.agent.reserve.package.model import PkgBuild, PkgBuilt, PkgIn, PkgSent, PkgTrouble
from awgbot.agent.reserve.record.model import DnsConf
from awgbot.agent.wire.pair.st import St, StPkg
from awgbot.agent.wire.pair.words import Pkg, PkgBad, PkgOk, Word


class Keys(Protocol):
    """Ключи переезда, которые нужны пакету (`pair/keys`; сверить с его договором): `K` — ключ пакета, `M` — ключ
    переезда, их поколения, отпечаток `M`. Ключей нет — `None`: пакет не собирается."""

    def k(self) -> bytes | None: ...

    def m(self) -> bytes | None: ...

    def gens(self) -> tuple[int, int]:
        """(поколение `M`, поколение `K`)."""

    def m_print(self, m: bytes) -> str: ...


class Session(Protocol):
    """Сессия канала пары (`session`; сверить с его договором)."""

    def say(self, word: Word) -> bool:
        """Слово второй стороне; `False` — сессии нет."""

    def alive(self) -> bool: ...

    def peer_st(self) -> St | None: ...


class Package(Protocol):
    # ── основа: сборка и отправка ────────────────────────────────────────────
    def mark(self) -> None:
        """Правка, которой журнал не везёт (ключи пары, настройки из белого списка пакета, настройка DNS-записи,
        старт): следующий пакет — не раньше `BATCH_S`. Отметка в памяти; правки после сборки уходят следующим."""

    def due(self) -> bool:
        """Пора ли собирать: пара есть, сессия жива и вторая сторона не «не на связи»; мои пользователи на своём
        сервере (или переезд на шаге `pkg`); прошлой отправки нет (без ответа дольше `SENDING_STALE_S` —
        несостоявшаяся); отступ отвергнутого прошёл (снимается новой сессией, подтверждением и `st` второй стороны,
        где зона больше не занята); по отметке правки — с `BATCH_S`, по сроку — `reserve.pkg_minutes` ± 40 %, плановый
        снимок журнала; `st` второй стороны называет не подтверждённый пакет — отметка заново. Ничего не пишет."""

    def build(self, *, force: bool = False) -> PkgBuilt | None:
        """Собрать пакет из частей (порядок: части вне базы, копия базы, при журнале — `durable()` до отправки
        прочитанного, затем часть `ui`), запечатать (`Seal.seal`), проверить предел канала (`MAX_SIZE`). Без `force` —
        только если отпечаток содержимого сменился, иначе `None`; ключей нет — `None`. Отказ — `PkgFailed(fault,
        detail)`: `size` (реплика больше предела канала — узнаётся при подготовке, не на переезде), `parts`, `seal`,
        `store`, `other`; поколение растёт с каждой сборкой, отметка «ждёт подтверждения» — после проверки предела."""

    def send(self) -> bool:
        """Собранный пакет — частями `pkg{gen, fp, i, n, blob, mf, db_size, jrn}` по сессии; `False` — сессии нет
        (отправка несостоявшаяся, отступ как у отвергнутого)."""

    def execute(self, op: PkgBuild, key: str) -> Event:
        """Исполнитель `Call(PkgBuild)` автомата `out` (ключ идемпотентности — `key`: повтор того же ключа отдаёт
        прежний исход): собрать и отправить. Исход — событие тому же автомату: `effect_done{PkgGone}` (ушёл или
        не нужен — `unchanged`), `pkg:bad{PkgBadBody(local=True)}` (не собран, не ушёл)."""

    # ── обе стороны: слова ───────────────────────────────────────────────────
    def word_in(self, word: Pkg | PkgOk | PkgBad) -> None:
        """Слово второй стороны. `pkg` — часть в сборку сессии (больше `MAX_CHUNKS` или `MAX_SIZE` — отказ `size`);
        целый — заголовок сверяется с поколением и отпечатком, пакет — на диск (атомарно, 0600), отметка — поколение,
        отпечаток, поколение и отпечаток `M`, размер базы; при журнале — учтённое снимком снимается из сегментов;
        ответ `pkg_ok` / `pkg_bad{code}`; при моём госте её пользователей — отказ `busy` (новый пакет сбил бы поколение
        возврата). `pkg_ok` не того поколения — ничего; своего — подтверждён, отступ снят, отметка правки снята, если
        правка была до сборки; событие `pkg:ok{PkgAck}` автомату `out`. `pkg_bad` — отступ повтора удвоением до
        `RETRY_MAX_S`, событие `pkg:bad{PkgBadBody(local=False)}`."""

    # ── чтения ───────────────────────────────────────────────────────────────
    def sent(self) -> PkgSent | None:
        """Последний подтверждённый вторым сервером пакет; `None` — не было."""

    def received(self) -> PkgIn | None:
        """Пакет второго сервера у меня; файла нет или не та версия записи — `None` (данных для приёма нет)."""

    def st_part(self) -> StPkg:
        """Часть `st.pkg`: поколение и отпечаток пакета второй стороны у меня (нет — нули)."""

    def trouble(self) -> PkgTrouble | None:
        """Почему пакет сейчас не уходит; `None` — уходит."""

    def replica(self, *, marks: bool = False) -> tuple[bytes, SnapMarks | None]:
        """Реплика своей базы (согласованный снимок, очищенный по реестру; `assert_clean` пройден) и при `marks` —
        отметки журнала той же копии (события по `i` и строки счётчиков по `cs` в ней учтены). Без секретов основы:
        закрытых ключей устройств, фразы и ключа копий, ключей слотов, токенов ботов шлюзов, местных строк."""

    def in_drop(self) -> None:
        """Пакет второй стороны и его отметка — прочь (удаление пары, конец приёма); хранилище её журнала — тоже."""


class Seal(Protocol):
    """Печать пакета и снимка базы гостя ключами пары: обе стороны и процесс открытия. Отказ — `PkgFailed` с кодом
    (`format` — не та версия записи или не пакет; `print` — отпечаток не сошёлся; `seal` — не открылся ключом;
    `size` — больше предела); текста из ключей и содержимого в отказе нет."""

    def seal(self, parts: Mapping[str, object], blobs: Mapping[str, bytes], *, k: bytes, m: bytes, gen: int,
             m_gen: int, dns: DnsConf | None) -> bytes:
        """Запись: метка «AWGK», версия, поколения, `K` под `M`, конверт DNS под `M` (нет — 0), части под `K` (JSON —
        сжато; двоичные — как есть, реплика `db`), добивка до `STEP`, отпечаток BLAKE2b всего выше (открыт)."""

    def header(self, blob: bytes) -> tuple[int, int, str, bool]:
        """(поколение пакета, поколение `M`, отпечаток, есть ли конверт DNS) — без ключей."""

    def open_k(self, blob: bytes, m: bytes) -> bytes: ...

    def open_dns(self, blob: bytes, m: bytes) -> DnsConf | None: ...

    def open_parts(self, blob: bytes, k: bytes) -> Mapping[str, object]: ...

    def open_blob(self, blob: bytes, k: bytes, name: str = "db") -> bytes:
        """Двоичная часть, распакованная ступенями (вход по 64 КБ, выход не больше мегабайта за шаг) с пределом
        `MAX_DB`."""

    def seal_k_to(self, eph_pub: bytes, k: bytes, gen: int, oid: str) -> bytes:
        """Конверт `K` к разовому ключу процесса открытия второго сервера (слово `go`), привязанный к поколению пакета
        и номеру открытия."""

    def open_sealed_k(self, eph_priv: bytes, sealed: bytes, gen: int, oid: str) -> bytes: ...

    def snapshot_seal(self, k: bytes, meta: Mapping[str, object], db: bytes) -> bytes:
        """Снимок базы гостя `rep.bin` под `K`: метка «AWGS», версия `SNAP_RECORD`, размер базы открыт (по нему бот
        резерва ставит потолок памяти гостя без ключа)."""

    def snapshot_open(self, k: bytes, blob: bytes) -> tuple[Mapping[str, object], bytes]: ...


__all__ = ["Keys", "Package", "Seal", "Session"]
