"""api.py — договор модуля fw: команды core о файерволе хоста."""
from __future__ import annotations

from typing import Annotated, Protocol

from awgbot.core.fw.model import (GW_ELEMS, GW_ENV_LINES, TRY_MAX, TRY_MIN, AcctDevices, AcctImage, AcctLinks, AcctSubnets,
                                  Counted, DropImage, EnvLine, Forward, GwElem, GwLanTable, GwTable, HostPut, HostSpec,
                                  HostState, Relay, SetLive)
from awgbot.proto.ops import act, read
from awgbot.proto.types import Addr4, Applied, Max, Min

SetName = Annotated[str, Max(31)]        # имя набора таблицы хоста — из закрытого перечня core

DROP_MAX = 4096                          # адресов в списке блокировок


class Api(Protocol):
    @act
    def drop_put(self, addrs: Annotated[tuple[Addr4, ...], Max(DROP_MAX)], gen: int) -> Applied:
        """Заблокированные адреса — список целиком: пакеты с этих адресов через
        хост не пересылаются. Тот же список — хост не трогается; поколение не
        новее принятого при другом списке — `stale`."""

    @read
    def drop_get(self) -> DropImage:
        """Принятый список и его поколение."""

    @read
    def drop_live(self) -> tuple[Addr4, ...]:
        """Что стоит в ядре сейчас (расхождение с принятым core чинит сам, тактом)."""

    @act
    def host_put(self, spec: HostSpec) -> HostPut:
        """Таблица файервола хоста — принятая: она стоит в ядре и грузится при
        старте системы. Та же, что принята: в окне пробы хост не трогается
        (проба идёт дальше); срок пробы вышел, а принятая не вернулась, — она
        ставится в ядро, проба снята; вне пробы — в ядре или в файле загрузки её
        нет — ставится заново (`changed`), всё на месте — хост не трогается.
        Другая — проверяется, записывается в файл загрузки и ставится в ядро;
        шла проба — она снята, ответ это говорит. Каждая постановка закрепляет
        загрузку при старте системы. Ядро не приняло — прежний файл возвращён,
        `failed`."""

    @act
    def host_try(self, spec: HostSpec, seconds: Annotated[int, Min(TRY_MIN), Max(TRY_MAX)]) -> None:
        """Пробная таблица: только в ядро и только на срок — по сроку core сам
        возвращает принятую. Файл загрузки не трогается. Проба уже идёт —
        таблица меняется, срок остаётся прежним: продлить пробу нельзя. Срок
        прежней вышел (или её оборвал перезапуск), а принятая не вернулась, —
        сначала ставится принятая, не встала — `failed`; новая проба — всегда
        со своим сроком. Принятой таблицы ещё нет — `invalid`."""

    @act
    def host_try_end(self) -> bool:
        """Снять пробу сейчас: в ядре — принятая таблица (и у пробы, чей срок
        вышел или которую оборвал перезапуск, а принятая не вернулась).
        `false` — пробы не было."""

    @read
    def host_state(self) -> HostState:
        """Стоит ли таблица, совпадает ли файл загрузки с принятой, есть ли в ней
        маскарад, сколько секунд осталось пробе; кончилась ли проба, не вернув
        принятую (`try_over`)."""

    @read
    def host_set(self, name: SetName) -> SetLive:
        """Состав набора таблицы в ядре."""

    @read
    def host_counters(self, name: SetName) -> Annotated[tuple[Counted, ...], Max(65536)]:
        """Элементы динамического набора со счётчиками пакетов."""

    @read
    def host_relay(self) -> Relay:
        """Правило пересылки хвоста UDP и число пакетов, прошедших через него."""

    # ── учёт РФ-трафика ──────────────────────────────────────────────────────
    @read
    def acct_get(self) -> AcctImage | None:
        """Таблица учёта `inet awg_bot_acct` со слов ядра: её handle, показания
        счётчиков, состав карт «адрес → счётчик», число правил. Таблицы нет —
        `None`; не прочиталась (отказ nft, вывод не по форме) — `failed`: «не
        узнать» — не «нет»."""

    @act
    def acct_put(self, links: AcctLinks, subnets: AcctSubnets, pair_peer4: Addr4 | None, devices: AcctDevices) -> bool:
        """Состав учёта: линки шлюзов, подсети пользователей, адрес второго
        сервера в линке пары (нет пары — `None`), устройства со своими
        счётчиками. Текст таблицы рендерит core: правила — при смене состава,
        счётчики и карты — по разнице с ядром; показания не сбрасываются.
        `false` — писать было нечего (и когда линков нет: учёта нет, ядро не
        трогается). Проверка `nft -c` отвергла текст — `failed{why: check}`,
        таблица прежняя."""

    # ── сторона шлюза ────────────────────────────────────────────────────────
    @read
    def gw_table(self) -> GwTable:
        """Таблица защиты шлюза `inet awg_gw_guard` со слов ядра (ставит генератор
        обвязки): наборы с составом, цепочки, маскарад, порты SSH в правилах."""

    @read
    def gw_lan_table(self) -> GwLanTable:
        """Таблица локальной сети шлюза `inet awg_lan` — терсно: без элементов
        наборов, со счётчиками «наружу» и «DNS с роутера»."""

    @read(time="apply")              # две программы по сроку чтения: в класс «чтение» не укладываются
    def gw_forward(self) -> Forward:
        """Чужая цепочка `ip filter FORWARD`: политика и наши разрешения в ней."""

    @act
    def gw_set_put(self, name: SetName, elems: Annotated[tuple[GwElem, ...], Max(GW_ELEMS)]) -> bool:
        """Набор с динамикой таблицы защиты (`ssh_allow4`, `server4`, `lan4`) — состав
        целиком, одной транзакцией; пересечения схлопнуты, имена пропущены. Тот
        же состав — ядро не трогается. Иной набор — `invalid`; таблицы или
        набора нет — `invalid{why: absent}`."""

    @read
    def gw_env(self) -> Annotated[tuple[EnvLine, ...], Max(64)]:
        """Строки `/etc/awg-gw/firewall.env` как записаны."""

    @act
    def gw_env_put(self, lines: Annotated[tuple[EnvLine, ...], Max(GW_ENV_LINES)]) -> bool:
        """Обновить ключи `firewall.env` (закрытый перечень, значения по форме
        ключа — файл исполняется sh), остальное сохранить; тот же текст — файл
        не трогается."""

    # ── прежняя обвязка ──────────────────────────────────────────────────────
    @act
    def legacy_gate_drop(self) -> bool:
        """Снять прежние ворота SSH в ядре: переходы из INPUT и FORWARD в цепочку
        iptables `AWGBOT_SSH`, её содержимое и саму цепочку. Идемпотентно;
        `true` — что-то снято. Замок xtables занят — `busy` (это не «цепочки
        нет»); нет `iptables` — `unavailable`. Строки `PostUp` стража в
        конфигах интерфейсов — отдельно, `iface.postup_drop`."""
