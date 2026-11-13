"""api.py — договор модуля slots: слоты шлюзов на сервере.

Слот ведёт всё, что связывает сервер с одним шлюзом: устройство, линк и его
ключи, канал конфигурации, сопряжение и замену устройства, локальные подсети
за шлюзом, бота шлюза. Что слот несёт трафик доступа через шлюзы и когда его
переключать — модуль маршрутизации.

Вход канала (приветствие, снимок, ответ на документ, сессии) операциями не
становится: его зовёт канал внутри модуля.
"""
from __future__ import annotations

from typing import Protocol

from awgbot.agent.access.model import DeviceId
from awgbot.agent.slots.model import (BotChoice, BotToken, Card, ChannelState, Drift, JoinCommand, JoinId, JoinKind,
                                      JoinVerdict, Label, LanEntries, LanPut, NamedSlots, OldUplinks, PeerNets, Peers, Rekey,
                                      Slot, SlotId, Slots, SmbTunnel)
from awgbot.proto.ops import act, read
from awgbot.proto.types import Addr4


class Api(Protocol):
    # ── чтения ───────────────────────────────────────────────────────────────
    @read
    def list(self) -> Slots:
        """Все слоты: предпочтительный первым, затем по номеру."""

    @read
    def get(self, slot: SlotId) -> Slot:
        """Нет слота — `failed{why: no_slot}`."""

    @read
    def channel(self, slot: SlotId) -> ChannelState:
        """Канал конфигурации слота: сессия, возможности шлюза, возраст снимка,
        ответ на последний документ. Нет слота — `failed{why: no_slot}`."""

    # ── экраны ───────────────────────────────────────────────────────────────
    @read
    def card(self, slot: SlotId) -> Card:
        """Карточка слота со строками всех слотов. В пачку чтений не идёт: карточка
        досчитывает документ конфигурации слота и запоминает то, что досчитала (поколение,
        ответ шлюза на новый отпечаток, причину несобранного раздела), — запись в
        читающей транзакции пачки недопустима. Замера пинга нет (он — в памяти, `ping`
        строки). Нет слота — `failed{why: no_slot}`."""

    @read
    def resolver(self, slot: SlotId) -> Addr4 | None:
        """Адрес резолвера, который получит шлюз слота с VPN-транзитом (`None` — свой
        резолвер не настроен, шлюз возьмёт запасной через аплинк). Нет слота —
        `failed{why: no_slot}`."""

    @read
    def peers(self, slot: SlotId) -> Peers:
        """Соседи слота по связи подсетей и почему её нет. Нет слота — `failed{why: no_slot}`."""

    @read
    def peer_nets(self) -> PeerNets:
        """Связь подсетей всех слотов с VPN-транзитом."""

    @read
    def drift(self, slot: SlotId) -> Drift:
        """Расхождение конфигурации слота целиком. Как карточка, досчитывает документ слота
        — в пачку не идёт. Нет слота — `failed{why: no_slot}`."""

    @read
    def by_device(self, device: DeviceId) -> SlotId | None:
        """Слот устройства (`None` — устройство слоту не назначено)."""

    @read
    def rekey_slots(self) -> NamedSlots:
        """Слоты, которым смену ключей линка можно предложить каналом: на устройстве, шлюз
        принимает документ конфигурации."""

    @read
    def token_slots(self) -> NamedSlots:
        """Слоты, которым новый токен бота шлюза довезёт канал: на устройстве, шлюз
        принимает документ конфигурации."""

    @read
    def old_uplink(self) -> OldUplinks:
        """Слоты, чей шлюз ещё не поднимал аплинк нового интерфейса переезда профилей."""

    @read
    def smb_tunnel(self) -> SmbTunnel:
        """«SMB в туннеле»: тумблер и что мешает его включить."""

    # ── слот ──────────────────────────────────────────────────────────────
    @act(time="script")
    def remove(self, slot: SlotId) -> DeviceId | None:
        """Убрать слот. Он нёс трафик, а другой слот жив — трафик уходит на
        него; слот последний — доступ через шлюзы выключается. Линк первого
        слота остаётся с новыми ключами, прочих — снимается. Ответ — бывшее
        устройство слота (`None` — его уже нет). Гостевой экземпляр —
        `failed{why: guest}`."""

    @act
    def prefer(self, slot: SlotId | None) -> None:
        """Предпочтительный слот: берёт трафик при холодном старте. `None` —
        предпочтительного нет."""

    @act
    def label(self, slot: SlotId, label: Label) -> None:
        """Подпись места («дача»); пустая — снять."""

    @act(time="script")
    def lan_put(self, slot: SlotId, subnets: LanEntries, mode: bool) -> LanPut:
        """Локальные подсети за шлюзом и «за шлюзом — без VPN». Подсети — как
        ввёл человек, по записи на подсеть: годные записываются, остальные
        возвращаются с причиной. `mode` без единой подсети —
        `failed{why: lan_needed}`: по подсети шлюз находит свой адрес."""

    # ── ключи линка ───────────────────────────────────────────────────────
    @read
    def rekey_state(self, slot: SlotId) -> Rekey:
        """Идёт ли смена ключей линка и на какой она стадии."""

    @act(time="script")
    def rekey(self, slot: SlotId) -> Rekey:
        """Выпустить новые ключи линка; живые не тронуты, пока шлюз не
        согласится. Шлюз не на связи — предложение уйдёт при подключении.
        Смена уже идёт — `failed{why: rekey_active}` (у другого слота — с его
        номером в `data.slot`); шлюз смены каналом не умеет —
        `failed{why: old_agent}`; идёт подключение шлюза командой —
        `failed{why: joining}`; идёт набор обновлений — `failed{why: fleet}`;
        ключи не выпущены — `failed{why: link}` с ответом скрипта в `data.detail`;
        гостевой экземпляр — `failed{why: guest}`."""

    @act(time="script")
    def rekey_cancel(self, slot: SlotId) -> None:
        """Отозвать смену ключей, пока сервер не переключился: новые ключи
        убираются, шлюзу уходит отзыв (сразу или при подключении)."""

    # ── сопряжение ────────────────────────────────────────────────────────
    @act(time="script")
    def join_issue(self, kind: JoinKind, slot: SlotId | None, device: DeviceId | None,
                   bot: BotChoice) -> JoinCommand:
        """Выдать команду подключения шлюза. `new` — новый слот (`slot` —
        `None`); `replace` — другое устройство в слоте; `same` — то же
        устройство заново. `device` — своё устройство администратора без
        слота, `None` — завести новое. Прежняя заявка слота закрывается.
        `bot` без токена — шлюз без бота: решение пишется слоту с верным кодом;
        токен бота слоту задаёт `bot_put`.
        Отказы: `failed{why: no_admin}`, `no_slot`, `limit`, `device`, `fleet`,
        `link`, `bot`, `guest` (гостевой экземпляр)."""

    @act(time="script")
    def join_code(self, slot: SlotId, join: JoinId, code: str) -> JoinVerdict:
        """Код с экрана шлюза к заявке. Три неверных кода закрывают заявку.
        Гостевой экземпляр — `failed{why: guest}`."""

    @act(time="script")
    def join_cancel(self, slot: SlotId, join: JoinId) -> None:
        """Отменить сопряжение до принятого кода: шлюзу — отказ, линк слота —
        как был до заявки. Код уже принят — `failed{why: joined}`; гостевой
        экземпляр — `failed{why: guest}`."""

    # ── бот шлюза ─────────────────────────────────────────────────────────
    @act
    def bot_put(self, slot: SlotId, token: BotToken) -> None:
        """Новый токен бота шлюза: уедет шлюзу разделом документа. Бот сервера
        и бот, занятый другим шлюзом, не годятся — `failed{why: bot}`."""

    @act
    def bot_off(self, slot: SlotId) -> None:
        """Убрать бота шлюза: шлюз остаётся на связи с сервером, администратору
        пишет письмом."""

    # ── службы за шлюзами ─────────────────────────────────────────────────
    @act
    def smb_tunnel_put(self, on: bool) -> bool:
        """«SMB в туннеле»: имена SMB-служб за шлюзами — устройствам
        администратора. Ответ — записи резолвера администратора поставлены
        (сняты); `False` — тумблер переставлен, а записи не встали. Включить
        нельзя — `failed{why: smb}` (подпричина в `data.smb`); тумблер не
        записан в настройки — `failed{why: smb}` без `data.smb`, слова отказа —
        в `data.detail`, тумблер и записи прежние; гостевой экземпляр —
        `failed{why: guest}`."""
