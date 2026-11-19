"""model.py — типы процесса открытия (`take/proc`): вход процесса, сроки, итог.

Процесс открытия — единственный код на резерве, который видит `M`, `K` и части пакета основы. Его запускает служба
хоста временным юнитом с песочницей (`zone.open_start`: потолок памяти по размерам пакета и базы, без swap и дампов,
запись — только хранилище гостя и каталоги зоны, каталог данных резерва подменён пустым, виден только пакет второй
стороны и журнал второй стороны на чтение, окружения агента нет). Вход — одной строкой JSON файлом в каталоге службы
хоста в памяти (процесс читает и удаляет), вторая строка (конверт ключа) — файлом рядом, когда агент её передал.
Ход — операцией агента `reserve.open_step` (класс клиента `open`): шаги `acts.model.OpenStep`. Секретов в шагах нет.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.agent.reserve.record.model import DnsConf
from awgbot.agent.reserve.take.model import CodeSecret, SharesSecret
from awgbot.core.zone.model import ADDRS, EXTRAS, MEM_MB_MAX, STORE_MB_MAX, Clone, ZoneNets
from awgbot.proto.types import Addr4, Hidden, IfAddr4, Max, Min, Moment, Net4, Port

K_WAIT_S: Final = 120                    # конверт ключа от основы после публикации разового ключа (`key_timeout`)
TARGET_WAIT_S: Final = 30 * 60           # факт записи у авторитетного сервера — не дольше (`record_fact`)
FACT_POLL_S: Final = (15, 40)            # чтение факта записи — раз в столько секунд (сдвиг в пределах)
STEP_RETRY_S: Final = 2                  # агент не ответил на `open_step` — повтор с паузой, не дольше `STEP_BUDGET_S`
STEP_BUDGET_S: Final = 10                # затем процесс идёт дальше (итог агент узнает по коду юнита)
TOKEN_MAX: Final = 128                   # токен бота основы из части `conf.bot`: одна строка без пробелов

OpenKind = Literal["button", "dead", "rf", "code"]
ProcPath = Annotated[str, Max(4096)]     # путь файла или каталога хоста


@dataclass(frozen=True)
class OpenData:
    """Вход процесса (форма строки `core.zone.model.OpenInput`). Ключ — ровно одно из: точки кворума с ящиком
    (`shares`), аварийный код с точкой и ящиком (`code`), ожидание конверта ключа от основы (`await_k`; переезд
    кнопкой), ключ пакета открытым (`k`; только ручной запуск `awg-bot reserve open` с ключом). `kind` — вид
    переезда: `code` — граница `cut` (момент старта процесса по часам этого хоста) ложится в строку эпохи гостя.
    `oid` — номер открытия (`open_step` несёт его); `pkg_gen` — поколение пакета, которое агент видел; `nets` —
    подсети и таблица зоны (их называет агент из своих настроек: процесс передаёт их службе хоста как есть); `target` —
    адрес этого сервера для записи DNS; `dns` — настройка провайдера (путь с ключом основы: конверта DNS нет);
    `set_record` — менять ли запись (кнопкой и по согласию основы её меняет основа); `ttl` — TTL записи основы (путь
    с ключом основы); `webhook_port`, `self_host` — порт вебхука и собственный адрес резерва; `tg_pool` — пул адресов
    Telegram для слушателя; `channel_port` — порт канала шлюзов (пересылка в зону); `tg_take` — отметку «ставить
    вебхук» кладёт сам процесс (без записи)."""
    oid: Annotated[str, Min(16), Max(16)]
    kind: OpenKind
    pkg_gen: Annotated[int, Min(0)]
    nets: ZoneNets
    shares: SharesSecret | None = None
    code: CodeSecret | None = None
    await_k: bool = False
    k: Annotated[str, Max(64), Hidden()] = ""
    target: Addr4 | None = None
    dns: DnsConf | None = None
    set_record: bool = True
    ttl: Annotated[int, Min(0)] = 0
    webhook_port: Port | None = None
    self_host: Annotated[str, Max(253)] = ""
    tg_pool: Annotated[tuple[Net4, ...], Max(320)] = ()
    channel_port: Port | None = None
    tg_take: bool = False


@dataclass(frozen=True)
class TakeSpec:
    """Параметры подъёма клона (`zone.take`): клон основного интерфейса основы и клоны окна переезда профилей, адреса
    резолвера и его вышестоящие, адреса администратора, порт канала шлюзов, второй адрес клона и порт ответчика
    кворума, потолок памяти юнита гостя и размер хранилища (МБ; 0 — умолчания скрипта)."""
    clone: Clone
    extras: Annotated[tuple[Clone, ...], Max(EXTRAS)] = ()
    dns: Annotated[tuple[Addr4, ...], Max(ADDRS)] = ()
    upstreams: Annotated[tuple[Addr4, ...], Max(ADDRS)] = ()
    admin: Annotated[tuple[Addr4, ...], Max(ADDRS)] = ()
    channel_port: Port | None = None
    probe_addr: IfAddr4 | None = None
    probe_port: Port | None = None
    memory_mb: Annotated[int, Min(0), Max(MEM_MB_MAX)] = 0
    store_mb: Annotated[int, Min(0), Max(STORE_MB_MAX)] = 0


@dataclass(frozen=True)
class ProcPaths:
    """Файлы, с которыми процесс открытия работает сам (пути хоста по реестру владения называет вход программы; в
    тестах — под временным корнем): `pkg` — принятый пакет второй стороны (каталог данных агента, только чтение);
    `keep_jrn` — каталог журнала второй стороны у этого сервера (только чтение); `store` — корень хранилища гостя, в
    который процесс пишет (имена внутри — `guest.layout`); `rep` — снимок базы гостя на его диске (каталог пишет
    гость: читается как данные, без следования ссылкам); `guest_jrn` — каталог журнала данных гостя на его диске
    (чужой каталог: только чтение сборщиком базы гостя)."""
    pkg: ProcPath
    keep_jrn: ProcPath
    store: ProcPath
    rep: ProcPath
    guest_jrn: ProcPath


# итог процесса: код выхода юнита (0 — `done`, 1 — `fail`); stderr — хвостом в файл состояния зоны у службы хоста
Exit = Literal[0, 1]


@dataclass(frozen=True)
class Started:
    """Что процесс знает о себе с первого шага: номер открытия, вид, момент старта по часам этого хоста (у вида
    `code` — граница `cut`)."""
    oid: Annotated[str, Min(16), Max(16)]
    kind: OpenKind
    at: Moment


__all__ = ["Exit", "FACT_POLL_S", "K_WAIT_S", "OpenData", "OpenKind", "ProcPath", "ProcPaths", "STEP_BUDGET_S",
           "STEP_RETRY_S", "Started", "TARGET_WAIT_S", "TOKEN_MAX", "TakeSpec"]
