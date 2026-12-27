"""
callbacks.py — типизированные данные кнопок (aiogram CallbackData).

Общие для клавиатур и обработчиков. Один источник схемы данных — меньше
шансов рассинхронить строки между клавиатурой и обработчиком.

Префиксы, поля и разделители — те же, что у выпущенного бота: кнопки под
сообщениями, отправленными прежней сборкой, остаются в чатах и после
обновления разбираются теми же классами. Имена и введённые человеком строки
в данные не кладутся — только номер в показанном порядке и метка записи
(лимит Telegram — 64 байта на строку, а имена бывают длиннее).
"""

from __future__ import annotations

from typing import Self

from aiogram.filters.callback_data import CallbackData


class Menu(CallbackData, prefix="m"):
    """Навигация по меню. action: main|info|refresh|devices|gen_link|gen_qr|
    gen_file|clients|add_client (с главной)|add_client_<список>|new_name|new_devs|
    new_traffic («изменить» черновика нового профиля)|add_device_choice|add_device_pick|unassigned|
    expiring|traffic|traffic_local|here (текущий раздел панели в его корне)"""
    action: str


class GoCB(CallbackData, prefix="go"):
    """Дверь — слово в тексте богатого сообщения (`render/textfmt/rich` `go`): to — параметр, какой был бы у
    `/start <параметр>`. Обработчик — `handlers/door`."""
    to: str


class CancelCB(CallbackData, prefix="x"):
    """«✖️ Отмена» под приглашением к вводу: сбросить диалог и вернуть экран,
    с которого пришли (kind, ref — экран реестра bot/screens.py)."""
    kind: str
    ref: int = 0


class PresetCB(CallbackData, prefix="ps"):
    """Кнопка-пресет числа вместо ввода: kind — что выбираем (devlimit —
    лимит трафика устройства; cli_devs / cli_traffic — лимиты профиля;
    new_devs / new_traffic — шаги нового профиля; bc_days — дни продления в
    объявлении), ref — объект (устройство, профиль), val — значение; 0 у
    лимита — без лимита, -1 — «✏️ Другое»."""
    kind: str
    ref: int = 0
    val: int = 0


class NoteCB(CallbackData, prefix="nt"):
    """Кнопка действия на уведомлении (Notification.action): kind — extend
    (продлить профиль ref), unassigned (устройства без профиля), sub
    (подписка пользователя); gwcfg — «📤 Конфигурация» уведомлений до 3.3.1, кнопка
    устаревшая. Нажатие снимает кнопки с уведомления и открывает экран новым
    живым меню."""
    kind: str
    ref: int = 0


class ClientCB(CallbackData, prefix="c"):
    """Действия над пользователем (администратор). action: open|devices|add_device|add_device_slot|
    edit_name|edit_limit|edit_traffic|edit_period|period_keep_<шаг>|period_never_<шаг>|
    extend (с карточки)|extend_exp (из «🟡»)|extend_main (с главной)|resume_pause|resume_pause_yes|
    delete|delete_yes|regen_invite|ntf_<слой> (тумблер «уведомить»)|gen_for|traffic (трафик профиля по
    устройствам) и mig (переезд профиля) — для листания страниц"""
    action: str
    client_id: int = 0


class DeviceCB(CallbackData, prefix="d"):
    """Действия над устройством. action: open|connect_menu|gen_link|gen_qr|
    gen_file|gen_guide|reassign|transfer|transfer_yes|reinvite|
    edit_name|edit_traffic|rf_on|rf_off (доступ через шлюзы: в данных — чего
    хотят, а не «переключить»)|add|add_self|add_friend (add_self/add_friend —
    переключатель «для кого» на приглашении ввода имени)"""
    action: str
    device_id: int = 0


class PeriodCB(CallbackData, prefix="p"):
    """Выбор длительности периода. kind: day|week|month|year|never; keep_tgl —
    тумблер «сохранить остаток» на том же экране.
    ctx — контекст (create|extend), ref — id пользователя при extend, keep —
    сохранить неистраченный остаток (1 по умолчанию); в колбэке, а не в FSM:
    переживает рестарт."""
    kind: str
    ctx: str = ""
    ref: int = 0
    keep: int = 1


class GraceCB(CallbackData, prefix="gc"):
    """Кнопка отсрочки «Продли чуток?» в уведомлении об истечении.
    action: take (активировать). ref — id пользователя. Закрытие уведомления теперь
    через универсальный HideCB (последняя кнопка на любом уведомлении)."""
    action: str
    ref: int = 0


class HideCB(CallbackData, prefix="hd"):
    """Универсальная кнопка «Скрыть» — последней строкой на ЛЮБОМ проактивном
    уведомлении (Notification из services/scheduler), следе события (итоги
    переезда, отчёт рассылки, итог обновления после «⬅️ В меню») и погашенном
    меню с итогом. Нажатие удаляет само сообщение целиком (не просто прячет
    клавиатуру) и снимает его снимки списков. Живёт сутки — такт после полуночи
    снимает ряд с ней (кнопки действия над ней остаются). Без полей — cb.message
    уже знает, какое сообщение удалять; отдельный ref не нужен."""


class HideKeepCB(CallbackData, prefix="hdk"):
    """«Скрыть» у сообщения, которое человек оставляет себе (объявление администратора): нажатие то же, а такт
    после полуночи в любом чате снимает только кнопку — сообщение остаётся. Признак — в самой кнопке: он
    переживает перезапуск вместе с сообщением и его записью."""


class UpdateCB(CallbackData, prefix="upd"):
    """Обновления (набор: сервер AWG и шлюзы). action:
      install — открыть «⬆️ Обновления»: порядок хода и кнопка — там;
      go      — начать ход набора к tag, без второго вопроса;
      cancel  — «Отмена» вопроса прежних выпусков;
      retry   — «🔁 Повторить»: набор откатился или шлюз не вернулся вслед за сервером;
      mute    — выключить автоуведомления/стартовую проверку об обновлениях;
      menu    — «В меню» с итога обновления.
    tag — цель, которую показали человеку (уведомление, раздел): ставится
    только она. Обработчик пересчитывает цель; другая (условие на другую роль
    закрылось, вышел новый релиз) — всплывашка, установки нет. Кнопки прежних
    сообщений без тега — так же: что за ними обещано, уже не узнать.
    Без тега данные кнопки — прежние («upd:menu», «upd:install»): кнопки
    «В меню» и «Не уведомлять» не меняются, а старые разбираются."""
    action: str
    tag: str = ""

    def pack(self) -> str:
        packed = super().pack()
        return packed[:-1] if not self.tag and packed.endswith(self.__separator__) else packed

    @classmethod
    def unpack(cls, value: str) -> Self:
        if value.count(cls.__separator__) == 1:          # прежний образец: без тега
            value += cls.__separator__
        return super().unpack(value)


class PauseCB(CallbackData, prefix="pz"):
    """Приостановка подписки пользователем. action: ask (слой с пресетами дней) |
    pick (выбран пресет — пауза ставится сразу) | other (ввод своего числа) |
    resume (снять паузу, без подтверждения). ref — id пользователя, days —
    выбранное число дней (pick)."""
    action: str
    ref: int = 0
    days: int = 0


class BlockCB(CallbackData, prefix="bl"):
    """Ручные блокировки (администратор/пользователь).
    target: dev | cli — что блокируем (устройство/пользователя).
    action: menu_block | menu_unblock | block | unblock | pause_yes | pause_no |
            cancel.
    kind: silent | notified | user | all — тип бита (или «все» при снятии).
    days: длительность приостановки при блоке пользователя администратором (-1 = без паузы,
          0 = бессрочно, N = срочная). ref — id устройства или пользователя."""
    target: str
    action: str
    ref: int = 0
    kind: str = ""
    days: int = -1


class ReassignCB(CallbackData, prefix="ra"):
    """Привязка устройства без профиля к пользователю. device_id → client_id.
    stage: go — привязать (проверив слот); slot_yes/slot_no — ответ на вопрос
    «добавить слот, раз лимит исчерпан?»."""
    device_id: int
    client_id: int
    stage: str = "go"


class HelpCB(CallbackData, prefix="h"):
    """Меню помощи с настройкой. platform: apple|android|windows|mac|skip|root.
    У гостя те же кнопки: роутер гайдов принимает обе роли."""
    platform: str


class DelDeviceCB(CallbackData, prefix="dd"):
    """Подтверждение удаления устройства (усиленное для единственного).
    stage: ask|confirm — вторая ступень для единственного устройства."""
    device_id: int
    stage: str = "ask"


class GuideCB(CallbackData, prefix="g"):
    """Навигация по визарду-гайду. guide: root (выбор платформы)|apple|android|windows|mac|connect|
    connect_apple|toggle.
    step — номер шага (с 0). Состояние в callback, не в FSM — переживает рестарт.
    dev — устройство: выбранное (connect) или то, у которого открыт гайд (во всех его кнопках);
    kind — способ выдачи (link|qr|file): у connect — какой выдать, у прочих — каким уже выдан."""
    guide: str
    step: int = 0
    dev: int = 0
    kind: str = ""


class AdminSelfCB(CallbackData, prefix="as"):
    """Личные VPN-действия администратора над своей записью пользователя.
    action: add (с главной) | add_mine (из «📱 Мои устройства») | devices | gen_link | gen_qr | gen_file."""
    action: str


class FriendCB(CallbackData, prefix="fr"):
    """Действия в гостевом меню друга (invited).
    action: gen_link | gen_qr | gen_file | connect_menu | help | refresh | open | list.
    device_id — целевое устройство (мультидружба: у друга их может быть >1)."""
    action: str
    device_id: int = 0


class SetCB(CallbackData, prefix="set"):
    """Экран настроек. sec — раздел: root/notify/srv/fw/rt (+ rt_gw/rt_lists/
    rt_users)/email/subs/svc/mon/backup/upd/mig/mig_prep/ncl/lk («🔑 Ключи линка»
    в «🔧 Сервис»: act=do, key pick|ask|yes, val — слот);
    act — действие (open/toggle/edit/pick/do); key — dotted-ключ настройки или
    id действия; val — у toggle положение, которого хотят (on/off; у кнопок прежних
    выпусков пусто — они устаревшие), у pick — выбранное значение."""
    sec: str
    act: str = "open"
    key: str = ""
    val: str = ""


class RoutingCB(CallbackData, prefix="rt"):
    """Условная маршрутизация. action:
      panel   — раздел профиля: устройства с глаголом у каждого и вход в сайты;
      sites   — экран «📋 Свои сайты» (ref = client_id);
      on, off — доступ ОДНОМУ устройству, как названо (ref = device_id);
      all_on, all_off — всем устройствам профиля (ref = client_id);
      devs    — прежний экран устройств (кнопки из старых сообщений → panel);
      dev, all, apply, page, lent — экран с отметками из старых сообщений: устарели;
      add     — начать ввод доменов (tag="panel" — кнопка раздела: вернуться в него);
      del     — удалить домен (idx — позиция в списке, ref = client_id);
      clear   — спросить подтверждение очистки; clear_yes — очистить.
    Разрешение профилю от администратора — не здесь: SetCB(sec="rt", act="do",
    key="allow") в настройках.

    Домен в callback_data не носим: лимит Telegram — 64 байта на всю строку, а
    имена бывают длиннее. Позиция берётся из того же порядка, что показан
    пользователю (added_at, domain), и на применении перепроверяется по границам.
    """
    action: str
    ref: int = 0
    idx: int = -1
    tag: str = ""          # метка записи (entry_tag) для del: номер один соседа не спасёт


class BroadcastCB(CallbackData, prefix="bc"):
    """Объявление администратора. action:
      pick    — экран отметок с чистого листа (единственный вход, с главной);
      targets — он же как есть: листание, «Отмена» черновика, «изменить» у «Кому»;
      ext     — тумблер «⏱ Продлить подписку»;
      mode    — прежний выбор режима (кнопка старого образца → pick);
      tgl     — отметить/снять один профиль (ref = client_id);
      all     — отметить/снять всех (правило массового выбора);
      next    — «➡️ Продолжить»: дни продления, текст или проверка;
      days, text — «изменить» у ответа черновика;
      send    — отправить проверенное.

    Набор отмеченных профилей в callback_data НЕ носим: лимит Telegram — 64
    байта на строку, а профилей может быть сколько угодно. Он живёт в FSM-data,
    сюда приезжает только id того, что переключают.
    """
    action: str
    ref: int = 0


class GwJoinCB(CallbackData, prefix="gwj"):
    """Сообщение подключения шлюза командой: code («✏️ Ввести код»), cancel
    («⬅️ Отменить» / «↩️ Отменить замену»), cancel_yes, cancel_no (диалог
    отмены замены). jid — id сопряжения: кнопка относится только к своей
    заявке."""
    action: str
    slot: int = 0
    jid: str = ""


class GwFormerCB(CallbackData, prefix="gwf"):
    """Прежнее устройство после замены шлюза — вопрос в итоге сообщения подключения: drop («🗑 Удалить»), keep
    («Оставить»). device — это устройство, slot — слот замены, sign — отпечаток имени: после восстановления из чужой
    копии под этим номером может стоять другое."""
    action: str
    device: int
    slot: int
    sign: str


class GwMarkCB(CallbackData, prefix="gwm"):
    """Назначение машины в слот шлюза: pick_list|pick|mark_yes
    (из моих устройств), new_ask|new_yes (новая машина), remove_ask|remove_yes
    («🛑 Не шлюз?» из карточки устройства). slot — номер слота; 0 — новый слот."""
    action: str
    device_id: int = 0
    slot: int = 0


class GwSlotCB(CallbackData, prefix="gws"):
    """Слоты шлюзов. action:
      list — список слотов; card — карточка слота; add — новый слот;
      switch_ask|switch_yes — переложить трафик на слот; ping — замер;
      lan_nets|label — ввод локальных подсетей / подписи (FSM);
      remove_ask|remove_yes — убрать слот;
      failover — тумблер автопереключения;
      lan_ask|lan_yes — «🔀 VPN за шлюзом» с подтверждением;
      router — рецепт роутера (val — вкладка: mt|ow);
      edit — подэкран «✏️ Изменить»."""
    action: str
    slot: int = 0
    val: str = ""


class PageCB(CallbackData, prefix="pg", sep="|"):
    """Листание длинного списка: кнопок (правило: не больше десяти рядов на
    экране) и страниц текста (экраны-списки «online», «traffic», …, и экран
    «весь список» — screen «ls_<вид>», bot/lists/page). screen — имя списка,
    ref — его параметр (id профиля, слот), page — страница, back —
    упакованный колбэк, который рисует этот экран: хендлер листания
    запоминает страницу и отдаёт тот же колбэк заново. Разделитель «|»,
    потому что в back — свои двоеточия."""
    screen: str
    ref: int = 0
    page: int = 0
    back: str = ""




class ListCB(CallbackData, prefix="ls"):
    """Снимок списка события (bot/lists/snap): kind — вид (`snap`; прежние виды
    кнопок старых сообщений — пустой ответ), key — ключ снимка; ref и new —
    поля кнопок прежних выпусков, снимок их не читает. Листание — PageCB со
    screen="ls_snap" и back этим колбэком."""
    kind: str
    ref: int = 0
    key: str = ""
    new: int = 0
