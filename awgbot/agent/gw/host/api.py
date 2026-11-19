"""api.py — договор gw.host: обвязка шлюза. Процессов модуль не запускает; хост — через свою сторону хоста.

Кроме своего `Api` модуль исполняет протокол `peers.api.Service` общего договора сервера (живость и перезапуск
службы AWG; на шлюзе «интерфейс» — линк до сервера): `alive` — по `Link.up` последнего такта, `down_since` —
своим ключом состояния; `alive_refresh` — живое чтение `iface.show` линка; `restart` — мягкий перезапуск линка
(`iface.restart`) без пересборки обвязки. На проводе это операции `peers.*` той же формы, что у сервера:
`gw/host/build.py` отдаёт кортеж собранных — `gw.host` и `peers` (`roles.GATEWAY_ORDER` называет `peers` сразу после
`gw.host`).

Модуль объявляет ядру (`gw/host/build.py` → `Built`): такт `gw.host.follow` (перерезолв аплинка, раз в минуту,
сдвиг до 24 с; первый — через период со сдвигом, не на старте: отдельной задержки первого запуска у такта нет; ходит в
DNS — `network=True`). Проба, запись фактов и лечение — шаги такта
монитора (`gw.mon.tick`), своего расписания не имеют. Событий не выпускает: исходы транзакций отдаёт вызывающему
(`gw.cfg`, `gw.rekey`, `gw.join`). Отказ службы хоста — общей формы `unavailable{via: core, op, code, why,
detail}`.
"""
from __future__ import annotations

from typing import Annotated, Final, Protocol

from awgbot.agent.access.model import ADMINS, ON_HOST, internal, rule
from awgbot.agent.gw.host.model import (Applied, Env, Followed, Healed, Link, LinkPeer, Plumbing, Probe, ReassertWhy,
                                        Reasserted, Recovered, Stale, Uplink, UplinkPeer, UplinkPut)
from awgbot.agent.wire.gwchan.doc import EnvPut, LinkConf, UplinkConf
from awgbot.proto.ops import act, read
from awgbot.proto.types import Addr4, Bytes, Max, Min, Moment, Port


class Api(Protocol):
    # ── чтения последнего такта: без обращения к хосту ───────────────────────
    @read
    @rule(ADMINS, via=ON_HOST)
    def link(self) -> Link:
        """Линк до сервера по последнему такту (`at` — когда снят). До первого такта — «не узнать» (`unknown`,
        `up=False`, `alive=False`, полей без значения — `None`), `at` — «сейчас». Мгновенная."""

    @read
    @rule(ADMINS, via=ON_HOST)
    def uplink(self) -> Uplink:
        """Аплинк по последнему такту. До первого такта — «не узнать» (`iface=None`, `unknown`, политика `None`).
        Мгновенная."""

    @read
    @rule(ADMINS, via=ON_HOST)
    def plumbing(self) -> Plumbing:
        """Юнит обвязки, итог последнего прогона скрипта и несекретные факты того же обхода (интерфейс локальной
        сети и причина неприменённого раздела VPN-транзита, подсети интерфейса маршрута по умолчанию, штамп договора
        линка). До первого такта — «не узнать» (юнит и пометка `unknown`, автозапуск и факты обхода `None`).
        Монитор зовёт соседей после `observed` в том же такте — они видят поля этого такта. Мгновенная."""

    @read
    @internal
    def issued(self) -> Moment | None:
        """Метка выпуска применённого: старшая из своего ключа и метки хоста (`link.gw_issued`). Хост."""

    # ── чтения живьём ────────────────────────────────────────────────────────
    @read(time="script")
    @internal
    def probe(self) -> Probe:
        """Живой обход обвязки: линк, аплинк, таблица, юнит (с несекретными фактами `Plumbing`: интерфейс локальной
        сети, подсети интерфейса маршрута по умолчанию, штамп договора линка), проверки группы обвязки (пересылка,
        фильтр, маскарад и изоляция, цепочки, политика пересылки, автозапуск, политика и маскарад аплинка, маскарад
        пользователей и к роутеру, маршруты к Telegram и GitHub, подсети других шлюзов, линк). Ничего не
        сохраняет. Отказ службы хоста — `ok=None` у своей проверки или «не узнать» у своего факта, операция не
        отказывает. Зовёт монитор. Хост."""

    @read(time="script")
    @internal
    def env(self) -> Env:
        """Строки юнита обвязки (`link.gw_env`). Не прочитались — отказ службы хоста. Хост."""

    @read(time="script", secret=True)
    @internal
    def link_conf(self) -> LinkConf | None:
        """Установленный конфиг линка с ключами (`link.gw_link_get("link")` → текст `wgconf.from_lines`); нет —
        `None`. Ответ — секрет. Хост."""

    @read(time="script", secret=True)
    @internal
    def uplink_conf(self) -> UplinkConf | None:
        """Установленный конфиг аплинка без строк политики и ключи признания из юнита; нет — `None`. Секрет. Хост."""

    @read(time="script")
    @internal
    def link_peer(self) -> LinkPeer | None:
        """Пир линка в ядре сейчас (`iface.show`); `None` — не узнать (хост не ответил, интерфейса нет, пиров не
        один): «не узнать» не значит «сервер не виден». `alive` — по порогу этого модуля
        (`app.gateway.handshake_max_age`, читается на каждом вызове). Зовут подсказка адреса (`gw.reserve`) и поиск
        рабочего конфига (`gw.rekey`). Хост."""

    @read(time="script")
    @internal
    def uplink_peer(self) -> UplinkPeer | None:
        """Рукопожатие аплинка в ядре сейчас (`iface.handshake` интерфейса аплинка) — живое чтение, а не факт такта
        монитора (такт идёт раз в минуты: возраст рукопожатия в нём застыл). Интерфейс аплинка — тот, что назвал
        скрипт обвязки при применении, иначе тем же правилом, что обход; аплинка нет — `None`; назван, а в ядре его
        нет — `absent` (не «аплинка нет»). Служба хоста не ответила (имя аплинка или рукопожатие не прочитаны) —
        отказ общей формы: «не узнать» — не «аплинка нет». Зовёт обход Telegram через резерв (`gw.reserve`). Хост."""

    @read(time="script")
    @internal
    def claim(self) -> Annotated[str, Max(1024)] | None:
        """Токен пометки «я шлюз с таким аплинком» (`wire.gwchan.sign.sign` ключом линка: открытый ключ интерфейса
        аплинка со слов ядра и имя машины) — если пометка шлюза у сервера `unmarked`, `foreign` или `unconfirmed`;
        помечен (`confirmed`), пометка не узнана (`unknown`) или аплинка нет — `None`. Побочных эффектов нет. Зовёт
        канал. Хост."""

    # ── такт монитора ────────────────────────────────────────────────────────
    @act
    @internal
    def observed(self, probe: Probe) -> Link:
        """Запомнить факты такта (линк, аплинк, юнит), досчитать месячный счёт линка по счётчикам и момент «линк
        лежит с» (для `peers.alive`). Зовёт монитор внутри транзакции такта. Мгновенная."""

    @act(time="script")
    @internal
    def heal(self, stale: Stale) -> Healed:
        """Самолечение после такта: недостающие части политики аплинка ставятся сразу; пропавшие диапазоны
        Telegram, маскарад пользователей не на интерфейсе маршрута по умолчанию, маскарад к роутеру (с
        перепроверкой на свежем состоянии) — перевыставлением обвязки не чаще `REASSERT_GAP_S`. Хост."""

    # ── транзакции постановки (под замком применения) ────────────────────────
    @act(time="script")
    @internal
    def reassert(self, why: ReassertWhy, throttled: bool = False) -> Reasserted:
        """Перевыставить обвязку (`link.gw_reassert`). Единственный путь к рестарту юнита. Под замком применения без
        ожидания: идёт применение — `busy{why: applying}`; юнит в `activating` — `busy{why: activating}`.
        `throttled` — не чаще `REASSERT_GAP_S` (общая отметка с тактом): рано — ответ `throttled`. Хост."""

    @act(time="script")
    @internal
    def apply(self, env: EnvPut, link: LinkConf | None) -> Applied:
        """Строки юнита и (если прислан и отличается) конфиг линка — одной транзакцией: юнит → конфиг линка → проба
        рукопожатия (до `LINK_PROBE_S`, только после перезапуска линка; рукопожатие до перезапуска не в счёт) →
        перевыставление; отказ на любом шаге — юнит прежним текстом, прежний конфиг линка, перевыставление. Долго
        идущий юнит (до `UNIT_WAIT_S`) — ждём; не дождались — `retry{still_applying}`. Идёт другое применение в
        этом процессе (документ, транзакция аплинка, перевыставление) — ждём его конца (замок применения с
        ожиданием, как прежде); юнит в `activating` до начала или обвязка у службы хоста занята до записи строк
        юнита — `busy`, ничего не тронуто; занята на постановке линка уже после записи строк — строки возвращены,
        `retry{busy}`. Строки юнита сравниваются с прочитанными: служба хоста не ответила — отказ общей формы; юнит
        не прочитан по существу (`failed`) — изменились все ключи, пишутся все. Зовёт `gw.cfg`. Долгая (до 8
        минут)."""

    @act(time="script")
    @internal
    def uplink_put(self, up: UplinkConf, fresh: bool = False,
                   wait: Annotated[int, Min(0), Max(20)] = 20) -> UplinkPut:
        """Новый конфиг аплинка одной транзакцией под замком обвязки (его держит служба хоста:
        `link.gw_uplink_begin` → проба `UPLINK_PROBE_S` → `link.gw_uplink_end`): журнал → ключи признания и конфиг
        → проба → фиксация либо откат. `fresh` — аплинка не было (первый аплинк шлюза, подключённого командой):
        интерфейс аплинка не найден — имя по умолчанию скрипта обвязки `awg0`; без `fresh` не найден —
        `refused{uplink_unnamed}`. Откат службой хоста не исполнен (отказ операции, кроме формы) —
        `revert_pending`, журнал остаётся. Журнал прерванной или отложенной транзакции — откат до новой. Замок
        агента или обвязки занят, транзакция не начиналась — `busy{why: applying}`. Долгая (≤ 2 минут)."""

    @act(time="script")
    @internal
    def uplink_keys_put(self, up: UplinkConf) -> UplinkPut:
        """Только ключи признания из `up` (стоящий конфиг ими признаётся): `applied` либо `refused` (служба хоста
        отказала по существу: `why` — код её отказа); занято или служба хоста временно недоступна —
        `busy{why: applying}`. Хост."""

    @act(time="script")
    @internal
    def uplink_recover(self) -> Recovered | None:
        """Журнал транзакции аплинка есть, а транзакции нет (агент перезапустился посреди, откат был отложен):
        прежний конфиг и прежние ключи признания назад. Журнала нет или замки заняты — `None`. Хост."""

    @act(time="script")
    @internal
    def link_switch(self, conf: LinkConf, joining: bool = False) -> Applied:
        """Поставить конфиг линка как есть (переход ключей, возврат прежних). `joining` — шлюз в сопряжении: юнита
        ещё нет, окружение проверки — из `AllowedIPs` самого конфига без /30 линка: первая подсеть — подсеть
        пользователей (`client_subnet`), остальные — подсети соседей (`peer_lan_nets`); конфиг по токену (только
        /30) — окружения нет (вид проверки служба хоста узнаёт по конфигу). Идёт применение в этом процессе — ждём его конца
        (замок применения с ожиданием, как прежде); обвязка у службы хоста занята — `busy{why: applying}`. Зовёт `gw.rekey`. Хост."""

    @act(time="script")
    @internal
    def link_peer_put(self, addr: Addr4, port: Port) -> bool:
        """Адрес второй стороны линка в ядре без перезапуска (`iface.peer_endpoint_live`); конфиг не трогается.
        Только подсказка адреса сервера (`gw.reserve`). Пира нет — `failed{why: no_peer}`. Ответ — встал ли. Хост."""

    @act(time="script")
    @internal
    def uplink_follow(self, name: Annotated[str, Max(253)] = "", expect: Addr4 | None = None) -> Followed:
        """Перерезолв аплинка. Без аргументов (такт): рукопожатие старше `UPLINK_STALE_S` — имя Endpoint
        разрешается заново (≤ 3 с), адрес другой — ставится в ядро без перезапуска; адрес, приколотый записью,
        кэшем резолвера не перебивается. С `name`/`expect` (повод называет `gw.reserve`): адрес берётся у
        авторитетного сервера записи (`common/dnsauth`) и ставится, если это `expect`, — прикол на срок записи.
        Строка журнала, событий нет. Хост + DNS (≤ 3 с)."""

    @act(time="script")
    @internal
    def quarantine_put(self, conf: LinkConf, channel_port: Port | None) -> Applied:
        """Линк на ключах токена с карантинной таблицей (`link.gw_join`). Зовёт `gw.join`. Хост."""

    @act(time="script")
    @internal
    def install(self, channel_port: Port | None, env: EnvPut) -> Applied:
        """Полная обвязка после сопряжения (карантин уходит, появляется юнит) — заданием службы хоста
        (`link.gw_join_finish` + `job.wait` до `INSTALL_WAIT_S` с запасом ожидания ядра). Не дождались —
        `retry{still_applying}`: задание идёт дальше само. Идёт такое же (в этом процессе или задание службы хоста
        ещё не кончилось) — `busy{why: applying}`, второе не запускается. Зовёт `gw.join`. Долгая."""

    @act
    @internal
    def issued_raise(self, at: Moment) -> None:
        """Метка выпуска применённого — не старее `at` (после смены ключей линка; `link.gw_issued_put`). Хост."""

    @act
    @internal
    def month_merge(self, month: Annotated[str, Max(7)], rx: Bytes, tx: Bytes) -> bool:
        """Продолжить счёт того же месяца цифрами с сервера (после переустановки) — один раз на месяц. Ответ —
        перенесено ли. Зовёт `gw.keep`. Мгновенная."""


_ALL: Final = frozenset({"link", "uplink", "plumbing", "issued", "probe", "env", "link_conf", "uplink_conf",
                         "link_peer", "uplink_peer", "claim", "observed", "heal", "reassert", "apply", "uplink_put",
                         "uplink_keys_put", "uplink_recover", "link_switch", "link_peer_put", "uplink_follow",
                         "quarantine_put", "install", "issued_raise", "month_merge"})
SERVED: Final = {"gateway": _ALL}
