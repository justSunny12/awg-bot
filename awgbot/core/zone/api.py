"""api.py — договор модуля zone: гостевая зона резерва под core.

Скрипт зоны `reserve-zone-setup.sh` запускает core из каталога поставки;
окружение (пути зоны — константы core, подсети и таблица — `ZoneNets` на
каждый вызов, параметры клона) собирает core по форме. Конфиг клона до core
доходит параметрами (`Clone`), текст собирает core и отдаёт скрипту вводом;
конфиги дополнительных клонов core кладёт в хранилище гостя сам. Подъём
клона и пакеты зоны идут дольше класса «скрипт» — это задания (`Started`,
итог — `job.wait`).
"""
from __future__ import annotations

from typing import Annotated, Protocol

from awgbot.core.job.model import Started
from awgbot.core.zone.model import (ADDRS, EXTRAS, KV, MEM_MB_MAX, STORE_MB_MAX, CertHost, Clone, GuestFile, KvLine,
                                    OpenInput, OpenLine, OpenState, PeerState, Probe, QuoEnv, Relay, Script, Size,
                                    Tool, WebhookCert, ZoneNets)
from awgbot.proto.ops import act, read
from awgbot.proto.types import Addr4, Fd, IfAddr4, IfName, Max, Min, Port


class Api(Protocol):
    @read(time="apply")
    def plan(self, nets: ZoneNets) -> Annotated[tuple[KvLine, ...], Max(KV)]:
        """`--plan`: хранилище, CAKE, пространство, awg, порт вебхука — строками
        «ключ=значение» скрипта; скрипт отказал — `failed` с хвостом."""

    @read(time="apply")
    def status(self, nets: ZoneNets) -> Annotated[tuple[KvLine, ...], Max(KV)]:
        """`--status` скрипта зоны строками «ключ=значение»."""

    @read
    def iface_show(self, iface: IfName) -> tuple[PeerState, ...]:
        """Пиры интерфейса в пространстве зоны со слов ядра: рукопожатия и
        счётчики (как `iface.show`, но внутри зоны; пространство — константа
        core). `iface` — сторона линка слота (`awglink`, `awglink2`…) или клон
        из состояния зоны; иное имя — `invalid`. Интерфейса или пространства
        нет, программа отказала — `failed` без ключей: «не прочитан» — не «пиров нет»."""

    @act
    def link_del(self, iface: IfName) -> bool:
        """Снять сторону линка слота в пространстве зоны (`ip link del`); конфиг
        стороны в каталоге линков убирает агент. Имя — только по форме линка
        слота, иначе `invalid`. `false` — интерфейса (или самой зоны) нет:
        снимать нечего; интерфейс есть, а не снялся — `failed`."""

    @act(time="script")
    def shell(self, nets: ZoneNets, channel_port: Port) -> Script:
        """Зона-оболочка (`--shell`): пространство, таблица, стороны постоянных
        линков шлюзов основы; `channel_port` — порт гостевого канала во вход
        таблицы зоны. Отказ скрипта — итог `ok=False` с хвостом."""

    @act
    def store_mount(self, nets: ZoneNets, size_mb: Annotated[int, Min(0), Max(STORE_MB_MAX)]) -> Script:
        """Смонтировать хранилище гостя (`--store`); `size_mb` — размер tmpfs,
        0 — умолчание скрипта (смонтированное не трогается)."""

    @act(time="script")
    def take(self, nets: ZoneNets, clone: Clone, extras: Annotated[tuple[Clone, ...], Max(EXTRAS)],
             dns: Annotated[tuple[Addr4, ...], Max(ADDRS)], upstreams: Annotated[tuple[Addr4, ...], Max(ADDRS)],
             admin: Annotated[tuple[Addr4, ...], Max(ADDRS)], channel_port: Port | None, probe_addr: IfAddr4 | None,
             probe_port: Port | None, memory_mb: Annotated[int, Min(0), Max(MEM_MB_MAX)],
             store_mb: Annotated[int, Min(0), Max(STORE_MB_MAX)]) -> Started:
        """Клон интерфейса основы, veth, резолвер зоны и юниты гостя (`--take`) —
        заданием (до 240 с): конфиг клона core собирает из `clone` и отдаёт
        скрипту вводом, конфиги `extras` (окно переезда профилей) кладёт в
        хранилище гостя; `probe_addr` — второй адрес клона для ответчика
        кворума; `memory_mb`, `store_mb` — потолок памяти гостя (не выше памяти
        хоста без запаса для его служб) и размер хранилища (0 — умолчания скрипта). Идёт другое
        задание зоны — `busy`; гостевой экземпляр работает или systemd о нём не
        ответил — `busy{why: guest}`, ничего не тронуто (скрипт отдаёт гостю его
        каталоги последним шагом)."""

    @act(time="script")
    def serve(self, nets: ZoneNets, webhook_port: Port | None) -> Script:
        """Подача трафика в зону (`--serve`): DNAT вебхука на `webhook_port` (нет — без него)."""

    @act(time="script")
    def relay(self, nets: ZoneNets, to: Relay) -> Script:
        """Пересылка хвоста основе (`--relay`): `to` — «адрес:порт»."""

    @act
    def relay_flush(self, nets: ZoneNets) -> Script:
        """Записи conntrack по портам клонов — прочь (`--relay-flush`), когда DNAT
        хвоста уже в таблице хоста."""

    @act(time="script")
    def teardown(self, nets: ZoneNets) -> Script:
        """Снять зону переезда (`--teardown`): клоны, veth, юниты гостя; оболочка остаётся.
        Идёт подъём зоны (`take`) — снятие ждёт его итога; не дождалось — `busy{why: job}`."""

    @act(time="script")
    def wipe(self, nets: ZoneNets) -> Script:
        """Снять всё, включая оболочку и хранилище (`--wipe`); идёт подъём зоны — как у `teardown`."""

    @act
    def guest_mem(self, nets: ZoneNets, memory_mb: Annotated[int, Min(0), Max(MEM_MB_MAX)]) -> Script:
        """Потолок памяти юнита гостя заново (`--guest-mem`), как при `take` (не выше памяти хоста без запаса для его служб)."""

    @act(time="script")
    def install_tools(self, names: Annotated[tuple[Tool, ...], Max(2)]) -> Started:
        """Поставить пакеты зоны (apt-get без вопросов, до 15 минут) — заданием;
        нет apt-get — `unavailable{why: apt}`. Пусто — задание не заводится:
        `invalid`."""

    @act(time="script")
    def guest_start(self) -> None:
        """Юнит гостя — запустить (сброс прежнего отказа и старт); не встал — `failed`."""

    @act(time="script")
    def guest_stop(self) -> None:
        """Юнит гостя — остановить."""

    @read
    def guest_active(self) -> bool:
        """Жив ли юнит гостя; systemd не ответил — ложь."""

    @act
    def guest_put(self, name: GuestFile, data: Fd) -> None:
        """Положить гостю файл `name` из закрытого перечня — содержимое дескриптором
        (обычный файл, с начала): снимок реплики `rep.bin` — на диск гостя, пул адресов
        Telegram `tg_pool.json` (0644, секретов в нём нет) и отметку `tg_take` (0600) —
        в хранилище. Каталог, предел размера и права называет core; файл ложится
        закладкой (ссылка на пути — отказ), владелец — пользователь гостевого
        экземпляра. Больше предела — `limit`; пользователя нет — `failed{why: user}`;
        не записан — `failed{why: write}`. Процессу открытия — только `tg_take`: иное
        имя ему — `denied{why: class}`."""

    # ── процесс открытия резерва ─────────────────────────────────────────────
    @act
    def open_start(self, data: OpenInput, await_k: bool, pkg_bytes: Size, db_bytes: Size, rep_bytes: Size) -> None:
        """Запустить процесс открытия (`awg-bot reserve open`) временным юнитом
        `awg-bot-rsvopen` с песочницей. Агент называет данные: `data` — вход процесса
        (JSON одной строкой — секреты ложатся файлом 0600 в каталог core в памяти,
        процесс читает его и удаляет; в аргументы и журнал вход не идёт),
        `await_k` — процесс ждёт вторую строку (`open_send`), размеры пакета,
        базы (большей из базы основы и снимка) и файла снимка — из них core
        считает потолок памяти юнита. Программу, аргументы, свойства юнита и
        окружение составляет core. Каталоги записи зоны создаются до запуска
        (не создан — `failed{why: dir, path}`); прежний юнит процесса открытия
        останавливается; stderr процесса — в `rsvopen.err` состояния зоны
        (0600, с начала). Хранилище гостя перед запуском монтируется заново пустым
        (в нём могли остаться файлы и ссылки прежнего гостя, а процесс открытия
        заполняет его от root) — уже после остановки прежнего процесса открытия;
        диск гостя не трогается. Гостевой экземпляр работает
        или systemd о нём не ответил — `busy{why: guest}`, ничего не тронуто. Ответ —
        когда юнит поставлен; не поставлен, `systemd-run` или установщика нет на
        хосте — `failed`."""

    @act
    def open_send(self, line: OpenLine) -> None:
        """Вторая строка процессу открытия (конверт с ключом пакета) — файлом рядом
        со входом. Процесс запущен не с ожиданием или строку уже получил —
        `denied{why: not_waiting}`; юнит не работает — `denied{why: not_running}`;
        systemd не ответил — `failed`."""

    @read
    def open_state(self) -> OpenState:
        """Юнит процесса открытия: нет его, работает или завершился (с кодом и
        итогом systemd) и хвост stderr. systemd не ответил — `failed`: «не
        узнать» — не «не работает»."""

    @act
    def open_stop(self) -> None:
        """Остановить юнит процесса открытия (срыв, возврат на шаге подъёма);
        юнита нет — не отказ. Вход и конверт, не прочитанные процессом, — прочь."""

    @act(time="script")
    def webhook_cert(self, host: CertHost) -> WebhookCert:
        """Самоподписанный сертификат вебхука гостя на адрес или имя резерва (в
        SAN) — `openssl` у core; ключ (0600) и сертификат ложатся в хранилище
        гостя закладкой, владелец — пользователь гостевого экземпляра. `host` не адрес IP и не имя DNS — `invalid`; `openssl` отказал —
        `failed` с хвостом."""

    # ── зонды кворума (обе роли) ─────────────────────────────────────────────
    @read(time="apply")
    def quo_status(self, env: QuoEnv) -> Annotated[tuple[KvLine, ...], Max(KV)]:
        """`--status` скрипта зондов: пространство, интерфейсы, рукопожатия — строками «ключ=значение»."""

    @act(time="script")
    def quo_up(self, env: QuoEnv, name: IfName, probe: Probe, port: Port | None) -> Script:
        """Интерфейс зонда `name` поднят или обновлён (`--up`): конфиг собирает core
        из `probe` и отдаёт скрипту временным файлом своего каталога; `port` — порт
        ответчика той линии (правило выхода таблицы зондов), нет — порт из `env`."""

    @act(time="script")
    def quo_down(self, env: QuoEnv, name: IfName) -> Script:
        """Интерфейс зонда — снять (`--down`)."""

    @act(time="script")
    def quo_wipe(self, env: QuoEnv) -> Script:
        """Все зонды и пространство — прочь (`--wipe`)."""
