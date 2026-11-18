"""api.py — договор модуля link: жизненные циклы линков, которые ведут скрипты поставки.

Линк слота до шлюза и линк пары на сервере; линк, аплинк, полная обвязка и линк к
резерву на шлюзе. Агент называет действие и его данные типами; режим скрипта, имена и
формы переменных окружения, строки итога — закрытое службы хоста. Действия модуля —
исполнение на хосте: ответ — `Ran` (отказ скрипта — `end="refused"` с кодом причины,
снятие по сроку — `end="timeout"`), а отказ операции — только когда прогон не начат:
идёт прогон по тому же линку или замок обвязки занят — `busy`; каталога скриптов
поставки нет — `unavailable{why: scripts}`; значение не по форме — `invalid` с местом.
Ключи идут скрипту окружением, не аргументами; окружение вызывающего скрипту не
достаётся.

Классы клиентов: все операции — `agent`; `pair_state` — ещё и `cli` (аварийный путь
резерва при остановленном агенте). Операции с ответом-секретом помечены `secret=True`.
"""
from __future__ import annotations

from typing import Annotated, Protocol

from awgbot.core.iface.model import ConfStage
from awgbot.core.job.model import Started
from awgbot.core.link.model import (ADMIN_IPS, IFACE_NETS, PING_COUNT, PING_COUNT_MAX, SOURCES, UPLINK_WAIT_MAX, Conf,
                                    ConfKind, Endpoint, GwApplyHow, GwEnv, GwEnvKey, GwEnvPut, GwJoinHow, GwLinkHow, GwState, GwUplinkBeginHow, GwUplinkEndHow, I1, JoinId, Obf, PairJoinHow,
                                    PairLink, PairPeerHow, PairRekeyHow, PairRekeyStep, PairRollbackHow, PairSecret,
                                    PairStaged, PairState, RsvPutHow, RsvPutStep, RsvReassertHow, RsvState, RsvTgHow,
                                    RsvUpHow, SlotJoinHow, SlotJoinStep, SlotLink, SlotPing, SlotPutHow, SlotPutStep,
                                    SlotRekeyHow, SlotRekeyStep, SlotResetHow, SlotRollbackHow, Transfer, UplinkKeys)
from awgbot.core.model import Ran
from awgbot.proto.ops import act, read
from awgbot.proto.types import Addr4, IfName, Max, Min, Moment, Net4, Port, WgKey, WgPriv


class Api(Protocol):
    # ── линк слота до шлюза (сервер) ─────────────────────────────────────────
    @act(time="script")
    def slot_put(self, link: SlotLink, step: SlotPutStep) -> Ran[SlotPutHow]:
        """Линк слота стоит по своему конфигу. `reassert` — довести обвязку линка и
        переподнять его (юнит линка — на текущий шаблон); `adopt` — линк с конфигом и без
        юнита (копия восстановлена на пустом сервере): шаблон, экземпляр, подъём. Оба шага
        идемпотентны. Отказы исполнителя: `no_conf` (принимать нечего), `self_install`.
        Идёт прогон по тому же линку дольше 5 с — `busy{why: lock}`."""

    @act(time="script")
    def slot_join(self, link: SlotLink, step: SlotJoinStep, join: JoinId | None = None,
                  replace: bool = False) -> Ran[SlotJoinHow]:
        """Линк на ключах токена подключения шлюза. `stage` — новые ключи обеих сторон и
        конфиги со штампом сопряжения `join` (обязателен; по штампу файервол держит
        карантин); `replace` — замена устройства в слоте: прежние конфиги откладываются
        рядом до `drop` или `revert`. `revert` — прежние ключи на место и подъём линка;
        возвращать нечего — `how="nothing"`. `drop` — отложенное прочь. У `revert` и `drop`
        `join` и `replace` не называют — иначе `invalid{why: extra}`. Отказы исполнителя:
        `arg_missing`, `port_taken`, `no_endpoint`, `awg_gen1`, `tool_missing`,
        `link_down_prev` (линк на прежних ключах не поднялся)."""

    @act(time="script")
    def slot_rekey(self, link: SlotLink, step: SlotRekeyStep, i1: I1 | None = None) -> Ran[SlotRekeyHow]:
        """Смена ключей линка тем же устройством, по шагам. `stage` — новые ключи, PSK и
        обфускация обеих сторон ложатся рядом с живыми, линк не трогается; `i1` — строка I1
        шлюзовой стороне (только у `stage`, иначе `invalid{why: extra}`). `commit` — сторона
        сервера на новые ключи; линк не поднялся — прежние возвращены
        (`why="link_down_reverted"`). `revert` — новые прочь, а если уже подменялись —
        прежние на место (`link_down_prev` — линк на прежних не поднялся). `drop` — новые и
        отложенные прочь. Отказы исполнителя: `no_conf`, `conf_incomplete` (в конфигах нет
        Endpoint или ListenPort), `no_next` (`commit` без `stage`)."""

    @act(time="script")
    def slot_reset(self, link: SlotLink) -> Ran[SlotResetHow]:
        """Новые случайные ключи обеим сторонам сразу: прежнее устройство от линка отрезано,
        линк остаётся стоять (снятие шлюза из первого слота, отказ выдачи команды, вышедший
        срок кода). Отказы исполнителя — как у `slot_join(stage)` без `arg_missing`."""

    @act(time="script")
    def slot_rollback(self, link: SlotLink) -> Ran[SlotRollbackHow]:
        """Линк снят: интерфейс, юнит, конфиги обеих сторон. Идемпотентно."""

    @read(secret=True)
    def slot_side(self, iface: IfName, stage: ConfStage = "live") -> Conf:
        """Шлюзовая сторона линка слота, выданная этим сервером (`live`), или её новые ключи
        до смены (`next`) — строками вида `link`, с закрытым ключом шлюза (секрет: она едет
        шлюзу, из неё выводится ключ канала). Файла нет — `invalid{why: unknown}`; не
        прочитан или строка вне белого списка — `failed{why: read}`."""

    @read(time="apply")
    def slot_ping(self, iface: IfName, count: Annotated[int, Min(1), Max(PING_COUNT_MAX)] = PING_COUNT) -> SlotPing:
        """Пинг шлюза по линку слота `iface`: ICMP с сервера на адрес второй стороны линка
        (линк — /30, свой адрес — со слов ядра, второй выводится однозначно), `count`
        запросов по `PING_WAIT_S` с на ответ; ответ — медиана. Линка нет, адрес не /30 или
        шлюз не ответил — `ms=None`. Имя не по форме линка слота — `invalid`. Наружу с адреса
        шлюза ничего не уходит."""

    # ── линк пары серверов ───────────────────────────────────────────────────
    @act(time="script", secret=True)
    def pair_stage(self, link: PairLink) -> PairStaged:
        """Линк приглашения: ключи обеих сторон и обфускация создаются здесь, линк поднят,
        юнит заведён; `link.pair_id` обязателен. Ответ несёт ключи второй стороны — их везёт
        приглашение. Отказы исполнителя: `arg_missing`, `tool_missing`, `link_down`,
        `self_install`; после отказа конфиг со штампом мог лечь — снимает `pair_rollback`."""

    @act(time="script")
    def pair_join(self, link: PairLink, priv: WgPriv, peer_pub: WgKey, endpoint: Endpoint, obf: Obf) -> Ran[PairJoinHow]:
        """Линк принявшего на ключах приглашения: свой закрытый ключ, открытый ключ и адрес
        пригласившего, его обфускация; `link.pair_id` обязателен. Отказы исполнителя:
        `arg_missing`, `arg_shape` (второй рубеж скрипта), `link_down`, `self_install`."""

    @act(time="script")
    def pair_peer_put(self, link: PairLink, priv: WgPriv, peer_pub: WgKey, psk: WgPriv | None,
                      obf: Obf) -> Ran[PairPeerHow]:
        """Ключи линка после кода — у принявшего: адреса и Endpoint остаются из живого
        конфига. Линк на новых ключах не поднялся — прежние возвращены
        (`link_down_reverted`); значения не прошли второй рубеж — файлы как были
        (`arg_shape`). `no_conf` — линка пары нет."""

    @act(time="script")
    def pair_endpoint_put(self, link: PairLink, endpoint: Endpoint) -> Ran[PairPeerHow]:
        """Адрес второй стороны — в конфиг, интерфейс не трогается (ядро уже на этом
        адресе). Всё, кроме Endpoint, — из живого конфига. Идёт смена ключей —
        `rekey_running` (новые ключи легли бы поверх с прежним адресом: вызывающий
        повторяет после смены); `write` — конфиг не записался, живой не тронут."""

    @act(time="script", secret=True)
    def pair_rekey_stage(self, link: PairLink) -> PairStaged:
        """Новые ключи, PSK и обфускация линка пары — рядом с живым конфигом, линк не
        трогается. Ответ несёт ключи второй стороны и PSK. `no_conf` — линка пары нет."""

    @act(time="script")
    def pair_rekey(self, link: PairLink, step: PairRekeyStep) -> Ran[PairRekeyHow]:
        """`commit` — линк на новые ключи; не поднялся — прежние возвращены
        (`link_down_reverted`); новых нет — `no_next`. `drop` — новые и отложенные прежние
        прочь."""

    @act(time="script")
    def pair_rollback(self, link: PairLink) -> Ran[PairRollbackHow]:
        """Линк пары снят: юнит, интерфейс, конфиг и отложенные ключи. Идемпотентно."""

    @read
    def pair_state(self, iface: IfName) -> PairState:
        """Линк пары со слов хоста: конфиг, интерфейс, штамп, Endpoint как записан, идёт ли
        смена ключей. Конфиг есть, а не прочитан — `failed{why: read}`. Классы `agent`,
        `cli`."""

    @read(secret=True)
    def pair_keys(self, iface: IfName) -> PairSecret:
        """Общий и закрытый ключи линка пары — из них агент выводит ключ канала пары.
        Конфига нет — `invalid{why: unknown}`; не прочитан — `failed{why: read}`."""

    # ── сторона шлюза: линк, аплинк, полная обвязка ──────────────────────────
    @read
    def gw_state(self) -> GwState:
        """Обвязка шлюза со слов хоста: стоит ли юнит, что обвязка записала при последнем
        применении. Итог не записывался — `applied=False`, поля по умолчанию; файл итога
        есть, а не прочитан — `failed{why: read}`."""

    @read
    def gw_env(self) -> GwEnv:
        """Параметры обвязки из её юнита. Юнита нет — всё не задано; systemd или файл не
        ответили — `failed`: «не узнать» — не «пусто»."""

    @act
    def gw_env_put(self, patch: GwEnv, drop: Annotated[tuple[GwEnvKey, ...], Max(12)] = ()) -> GwEnvPut:
        """Переписать параметры обвязки: названные поля `patch` — записать, поля из `drop` —
        снять; юниты перечитываются. Не перечитались — прежний текст возвращён, `failed`.
        Замок обвязки занят дольше 5 с — `busy{why: script}`. В ответе — прежние значения
        тех же полей."""

    @read(secret=True)
    def gw_link_get(self, kind: ConfKind) -> Conf | None:
        """Стоящий конфиг вида `kind` строками по белому списку — с ключами (секрет: по нему
        агент шлюза собирает прежний конфиг для отката и ключ канала). Конфига нет — `None`;
        не прочитан или строка вне белого списка — `failed{why: read}`."""

    @read
    def gw_issued(self) -> Moment | None:
        """Метка выпуска конфигурации шлюза, записанная на хосте; не записывалась — `None`."""

    @act
    def gw_issued_put(self, at: Moment) -> bool:
        """Записать метку выпуска; та же — файл не трогается (`false`)."""

    @act(time="script")
    def gw_link_apply(self, conf: Conf, iface_nets: Annotated[tuple[Net4, ...], Max(IFACE_NETS)],
                      extra: GwEnv | None = None) -> Ran[GwLinkHow]:
        """Конфиг линка шлюза: строки проверяются по белому списку (`invalid`), файл
        собирает служба хоста, скрипт сверяет его вторым рубежом и ставит: без изменений,
        без перезапуска (`syncconf`) или перезапуском. `extra` — параметры обвязки сверх
        юнита (при сопряжении юнита ещё нет). Отказы исполнителя: `conf_rejected`,
        `syncconf`, `link_down`. Идёт транзакция аплинка — прогон ждёт её итога и идёт после
        него; замок обвязки (транзакцией или чужим прогоном) занят дольше срока ожидания —
        `busy{why: script}`."""

    @act(time="script")
    def gw_uplink_begin(self, conf: Conf, uplink_if: IfName, keys: UplinkKeys,
                        wait: Annotated[int, Min(0), Max(UPLINK_WAIT_MAX)]) -> Ran[GwUplinkBeginHow]:
        """Начать транзакцию аплинка: замок обвязки (ждать до `wait` с; занято — `busy`),
        ключи признания — в юнит, конфиг аплинка — скриптом (копия прежнего остаётся до
        итога). Замок остаётся у службы хоста до `gw_uplink_end` или до предельного срока
        удержания. Отказы исполнителя: `conf_rejected`, `uplink_no_table_off`,
        `uplink_backup`, `uplink_write`, `uplink_down_reverted` (аплинк на новом конфиге не
        поднялся — возвращён прежний), `uplink_prev_lost` (и прежний не вернулся)."""

    @act(time="script")
    def gw_uplink_end(self, uplink_if: IfName, commit: bool, restore: UplinkKeys | None = None) -> Ran[GwUplinkEndHow]:
        """Закончить транзакцию: `commit` — копию прежнего прочь; иначе прежний конфиг на
        место и подъём, `restore` — прежние ключи признания, возвращаются под тем же замком
        (`why="unit_restore"` — не вернулись). Копии нет — `how="unchanged"`. Замок
        отпускается в любом исходе. Без начатой транзакции — шаг под коротким замком;
        занято — `busy{why: script}`; начало транзакции ещё идёт — `busy{why: ours}`.
        Отказы исполнителя: `uplink_prev_write`, `uplink_down_prev`."""

    @act(time="script")
    def gw_join(self, conf: Conf, channel_port: Port | None) -> Ran[GwJoinHow]:
        """Линк по токену подключения с карантином. Отказы исполнителя: `conf_rejected`,
        `tool_missing`, `quarantine_rejected`, `link_down`. Замок обвязки — как у
        `gw_link_apply`: идущая транзакция аплинка — ждёт её итога; не дождались —
        `busy{why: script}`."""

    @act
    def gw_join_finish(self, channel_port: Port | None, extra: GwEnv) -> Started:
        """Полная обвязка после сопряжения — заданием `gwjoin` (на свежем хосте ставит
        пакеты; до `JOIN_FINISH_S`): исход — `job.wait`, `Ran[GwApplyHow]`, отказы
        исполнителя — как у `gw_reassert`. Идёт такое же — `busy{why: job}`. Идущую
        транзакцию аплинка задание ждёт до её итога."""

    @act(time="script")
    def gw_reassert(self) -> Ran[GwApplyHow]:
        """Полная обвязка заново по параметрам юнита (перезапуск юнита обвязки). Срок
        вызова вышел, а юнит ещё работает — отказ `timeout`: откатывать поверх нельзя,
        состояние читает `unit.state`. Отказы исполнителя — причины обвязки (`apply_wait`,
        `no_bundle`, `iface_down`, `subnet_unknown`, `lan_*`, `pkg_install`,
        `nft_rejected`, `dnsmasq_down`); предупреждения — `slot_foreign`, `uplink_unseen`."""

    # ── линк шлюза к резерву ─────────────────────────────────────────────────
    @read
    def gw_rsv_state(self) -> RsvState:
        """Линк к резерву со слов хоста — без запуска скрипта: конфиг, интерфейс, открыта ли
        пересылка и для кого, включён ли выход Bot API. Файл состояния не прочитан —
        `failed{why: read}`."""

    @read
    def gw_rsv_transfer(self) -> Transfer:
        """Счётчики линка к резерву со слов ядра (ключей в выводе нет); линка нет —
        `present=False`."""

    @act(time="script")
    def gw_rsv_up(self, conf: Conf, admin_ips: Annotated[tuple[Addr4, ...], Max(ADMIN_IPS)]) -> Ran[RsvUpHow]:
        """Линк шлюза к резерву: конфиг строками вида `rsvlink`, адреса устройств
        администратора. Тот же конфиг — `how="same"`, линк не трогается (обвязка
        перевыставляется). Отказы исполнителя: `conf_rejected`, `no_space`, `read`,
        `self_install`, `link_down`, `nft_rejected`."""

    @act(time="script")
    def gw_rsv_put(self, step: RsvPutStep,
                   sources: Annotated[tuple[Net4, ...], Max(SOURCES)] = ()) -> Ran[RsvPutHow]:
        """`open` — пересылка через линк для источников `sources` (пусто — `invalid{why:
        empty}`: закрыть — это `close`); `close` — пересылка закрыта; `down` — линк опущен,
        конфиг остаётся; `remove` — линк, юнит, конфиг и таблица сняты. У шагов, кроме
        `open`, `sources` не называют — иначе `invalid{why: extra}`. Отказ исполнителя
        `no_sources`."""

    @act(time="script")
    def gw_rsv_reassert(self) -> Ran[RsvReassertHow]:
        """Линк к резерву переподнят по своему конфигу; конфига нет — `how="no_conf"`."""

    @act(time="script")
    def gw_rsv_tg(self, on: bool) -> Ran[RsvTgHow]:
        """Выход Bot API через линк к резерву — метка сокетам процессов юнита части бота
        (`awg-bot.service`: Bot API говорит только бот) к набору сетей Telegram и правило
        маршрута по метке. Включён, но блок правил ещё не стоит, — `on_pending_link`
        (встанет вместе с линком) либо `on_pending_unit` (юнита части бота ещё нет:
        встанет следующим включением). Предупреждение `tg_block_dropped` — таблица с
        блоком не принята, обход снят."""
