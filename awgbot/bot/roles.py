"""roles.py — словарь роли установки: чем основной бот и агент шлюза различаются
в общих экранах.

Роль установки (`config.ROLE`: «client» — основной бот на ВПС, «gateway» —
агент на шлюзе) — не роль человека в чате (admin / client / invited —
`data["role"]`), поэтому модуль и параметр зовутся иначе: `roles.py`,
`BotRole`, в сигнатурах — `br`.

Словарь — данные, не поведение: законченные слова и фразы роли (хост в
падежах, цена перезапуска, что уходит в копию…), какие ключи настроек роль
читает (`keys`) и какие блоки у неё есть (`has`). Общий текст пишется один раз
с подстановкой слов роли — вместо двух функций и `if gateway`. В общих
модулях нет ветвлений по `br.name`: есть `br.has.<блок>`.

Умолчаний у полей нет: забытое во втором экземпляре поле роняет импорт.
Поля, законно пустые у одной роли, перечислены в OPTIONAL.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace as dataclasses_replace
from typing import Any

from awgbot.bot.callbacks import GwCB, Menu, SetCB


class RoleCB:
    """Переводчик между внутренним языком разделов — (раздел, действие, ключ,
    значение) — и колбэком роли. Классы колбэков не меняются: упакованные
    строки в чатах должны работать. У основного бота перевод прямой (SetCB).
    У агента — таблица имён, уже разосланных в чатах (GwCB), и общее правило
    для всего остального: GwCB(action="<раздел>/<действие>", val="<ключ>[|значение]").
    Разбор возвращает раздел пустым у ключевых действий (tgl/edit/cyc): его
    находят по ключам разделов (sections.section_of)."""

    def __init__(self, name: str):
        self.name = name

    def pack(self, sec: str, act: str = "open", key: str = "", val: str = ""):
        raise NotImplementedError

    def parse(self, data: str):
        raise NotImplementedError

    def menu(self):
        """Колбэк «⬅️ В меню» из корня настроек — главная роли."""
        raise NotImplementedError


class _MainCB(RoleCB):
    def pack(self, sec, act="open", key="", val=""):
        return SetCB(sec=sec, act=act, key=key, val=val)

    def parse(self, data):
        if not str(data or "").startswith("set:"):
            return None
        try:
            cb = SetCB.unpack(data)
        except (ValueError, TypeError):
            return None
        return cb.sec, cb.act, cb.key, cb.val

    def menu(self):
        return Menu(action="main")


# имена агента, уже разосланные в чатах: открытие разделов, ключевые действия, действия
_GW_OPEN = {"root": "settings", "notify": "notify", "email": "email", "mon": "mon",
            "svc": "svc", "upd": "updates", "ssh": "ssh", "lan": "lan"}
_GW_KEYED = {"toggle": "tgl", "edit": "edit", "cycle": "cyc"}
_GW_DO = {("email", "setup"): "em_setup", ("email", "check"): "em_check", ("email", "test"): "em_test",
          ("email", "forget"): "em_forget", ("email", "forget!"): "em_forget!",
          ("svc", "awg"): "restart", ("svc", "awg!"): "restart!",
          ("svc", "bot"): "botrestart", ("svc", "bot!"): "botrestart!"}
_GW_OPEN_R = {v: k for k, v in _GW_OPEN.items()}
_GW_KEYED_R = {v: k for k, v in _GW_KEYED.items()}
_GW_DO_R = {v: k for k, v in _GW_DO.items()}


class _GatewayCB(RoleCB):
    def pack(self, sec, act="open", key="", val=""):
        if act == "open" and sec in _GW_OPEN:
            return GwCB(action=_GW_OPEN[sec], val=key)
        if sec == "upd" and act == "toggle" and key == "notify":
            return GwCB(action="upd_toggle")
        if act in _GW_KEYED:
            return GwCB(action=_GW_KEYED[act], val=key)
        if act == "do" and (sec, key) in _GW_DO:
            return GwCB(action=_GW_DO[(sec, key)], val=val)
        return GwCB(action=f"{sec}/{act}", val=f"{key}|{val}" if val else key)

    def parse(self, data):
        if not str(data or "").startswith("gw:"):
            return None
        try:
            cb = GwCB.unpack(data)
        except (ValueError, TypeError):
            return None
        a, v = cb.action, cb.val or ""
        if a == "upd_toggle":
            return "upd", "toggle", "notify", ""
        if a in _GW_OPEN_R:
            return _GW_OPEN_R[a], "open", v, ""
        if a in _GW_KEYED_R:
            return "", _GW_KEYED_R[a], v, ""       # раздел — по ключу
        if a in _GW_DO_R:
            sec, key = _GW_DO_R[a]
            return sec, "do", key, v
        if "/" in a:
            sec, act = a.split("/", 1)
            key, _, val = v.partition("|")
            return sec, act, key, val
        return None

    def menu(self):
        return GwCB(action="panel")


@dataclass(frozen=True)
class Keys:
    """Какие ключи настроек читает роль."""
    monitor_minutes: str         # частота опроса монитора
    outage: str                  # порог простоя (у агента — молчание линка)
    outage_loud: str             # «Простой со звуком» для аварии простоя/линка
    temp_alert: str              # порог температуры; "" — у роли его нет (OPTIONAL)


@dataclass(frozen=True)
class Has:
    """Какие блоки общих разделов есть у роли."""
    email_resume: bool           # аварийный выход из паузы в «E-mail»
    migration: bool              # переезд профилей в «Сервисе»
    gw_emergency: bool = False   # аварийные смены секретов шлюзов в «Сервисе»: ключи линка, токен шлюза
    fleet: bool = False          # «⬆️ Обновления» — набор: сервер AWG и шлюзы одной кнопкой (у агента раздела нет)
    restart_mark_own: bool = False   # обещание «бот перезапускается» — отметкой в хранилище бота (бот шлюза)
    updates_stale: bool = False  # кнопки прежних «⬆️ Обновлений» роли — «устарели» (агент); без флага роль их не ведёт


@dataclass(frozen=True)
class BotRole:
    name: str                    # "main" | "gateway" — для логов, не для ветвлений
    host: str                    # сервер / шлюз
    host_gen: str                # сервера / шлюза
    host_loc: str                # сервере / шлюзе
    awg_restart_cost: str        # цена перезапуска AWG, когда роль трафик не несёт
    awg_restart_cost_carrying: str   # то же, когда несёт (у основного — та же фраза)
    bot_restart_cost: str
    svc_about: str               # строка раздела «🔧 Сервис», когда роль трафик не несёт
    svc_about_carrying: str      # то же, когда несёт (у основного — та же фраза)
    awg_restart_fail_hint: str   # следующий шаг при отказе «⚠️ AWG не перезапущен: …» (OPTIONAL)
    mail_alarms: str             # что считается аварией для писем
    email_purpose: str           # зачем роли почта
    email_forget_tail: str       # что перестанет работать без почты
    mon_outage: str              # «простой AWG дольше» / «линк молчит дольше»
    mon_outage_button: str       # «⏳ Простой» / «⏳ Линк»
    ssh_port_tail: str           # хвост приглашения порта SSH (OPTIONAL)
    settings_root: tuple[str, ...]   # разделы корня настроек по порядку
    subsections: tuple[str, ...]     # вложенные разделы («ncl» — «👥 События»)
    root_labels: dict            # подписи ролевых разделов корня (не из sections/): {id: «подпись»}
    role_screens: str            # «модуль:функция» — экраны ролевых разделов: async fn(sec, services, key) -> (text, markup)
    main_screen: str             # «модуль:функция» — главный экран роли: async fn(services, chat_id) -> (text, markup)
    keys: Keys
    has: Has
    cb: RoleCB = field(compare=False)   # переводчик колбэков роли
    root_text: str = ""          # «модуль:функция» — свой текст корня «⚙️ Настроек»: async fn(services) -> str (OPTIONAL)


# Поля, которые у одной из ролей законно пусты — сторож заполненности их пропускает.
OPTIONAL = frozenset({"keys.temp_alert", "ssh_port_tail", "subsections", "awg_restart_fail_hint", "root_text"})


MAIN = BotRole(
    name="main",
    host="сервер", host_gen="сервера", host_loc="сервере",
    awg_restart_cost="Все соединения оборвутся на несколько секунд и поднимутся сами",
    awg_restart_cost_carrying="Все соединения оборвутся на несколько секунд и поднимутся сами",
    bot_restart_cost="Вернётся через несколько секунд; сервер и соединения не трогаются",
    svc_about="Перезапуск AWG рвёт соединения на несколько секунд, перезапуск бота не влияет на пользователей",
    svc_about_carrying="Перезапуск AWG рвёт соединения на несколько секунд, перезапуск бота не влияет на пользователей",
    awg_restart_fail_hint="",
    mail_alarms="простой AWG, сбой шлюза, перегрузка сервера",
    email_purpose="для аварийного выхода из паузы по коду в письме, резервных копий и алертов об авариях",
    email_forget_tail="аварийный выход из паузы перестанет работать",
    mon_outage="простой AWG дольше",
    mon_outage_button="⏳ Простой",
    ssh_port_tail="",
    settings_root=("notify", "srv", "fw", "email", "subs", "backup", "rsv", "mon", "svc", "upd"),
    subsections=("ncl",),
    root_labels={"srv": "🖥 Сервер AWG", "fw": "🛡 SSH-доступ", "subs": "💳 Подписки", "rsv": "🛟 Резерв"},
    role_screens="awgbot.bot.handlers.settings.render:_screen",
    main_screen="awgbot.bot.handlers.common:admin_main_parts",
    keys=Keys(monitor_minutes="app.scheduler.monitor_minutes",
              outage="app.monitoring.service_failure_alert_minutes",
              outage_loud="app.monitoring.service_failure_alert_loud",
              temp_alert=""),
    has=Has(email_resume=True, migration=True, gw_emergency=True, fleet=True),
    cb=_MainCB("main"),
)

GATEWAY = BotRole(
    name="gateway",
    host="шлюз", host_gen="шлюза", host_loc="шлюзе",
    awg_restart_cost="Линк опустится и поднимется",
    awg_restart_cost_carrying="Линк опустится и поднимется — РФ-доступ у всех прервётся на секунды",
    bot_restart_cost="Вернётся через несколько секунд; без влияния на пользователей",
    svc_about="Перезапуск AWG переподнимает линк до сервера AWG; перезапуск бота на пользователей не влияет",
    # ветка «несёт трафик» выбрана по факту — оговорка «если несёт» здесь лишняя
    svc_about_carrying=("Перезапуск AWG переподнимает линк до сервера AWG — РФ-доступ у всех прервётся "
                        "на секунды; перезапуск бота на пользователей не влияет"),
    awg_restart_fail_hint="причина в «🩺 Здоровье»",
    mail_alarms="линк, выход наружу, обвязка, питание, перегрев, перегруз",
    email_purpose="для аварийных алертов, когда Telegram недоступен",
    email_forget_tail="аварийные алерты по почте перестанут уходить",
    mon_outage="линк молчит дольше",
    mon_outage_button="⏳ Линк",
    ssh_port_tail=". Проброс порта на роутере (при наличии) поправь сам",
    # порядок — как у основного бота; «⬆️ Обновлений» нет: шлюз обновляет сервер AWG
    settings_root=("notify", "ssh", "email", "mon", "svc"),
    subsections=(),
    root_labels={"ssh": "🛡 SSH-доступ"},
    role_screens="awgbot.bot.handlers.gateway:_section",
    main_screen="awgbot.bot.handlers.gateway.panel:panel_main_parts",
    keys=Keys(monitor_minutes="app.gateway.monitor_minutes",
              outage="app.gateway.handshake_max_age",
              outage_loud="app.gateway.link_alert_loud",
              temp_alert="app.gateway.temp_alert_c"),
    has=Has(email_resume=False, migration=False, updates_stale=True, restart_mark_own=True),
    cb=_GatewayCB("gateway"),
)


# Гость (гостевой экземпляр — возможность `guest` в привете агента): тот же основной бот,
# но «⚙️ Настройки» — только «🛟 Резерв»; разделов хоста (сервер, SSH, почта,
# подписки, бэкапы, обновления, сервис) нет — они действуют на хост основы,
# а он сейчас не здесь. Остальные строки — как у MAIN: пользователи и админ видят
# тот же бот.
GUEST = dataclasses_replace(MAIN, name="guest",
                            settings_root=("rsv",), subsections=(), root_labels={"rsv": "🛟 Резерв"},
                            has=Has(email_resume=True, migration=False, gw_emergency=False, fleet=False),
                            root_text="awgbot.bot.handlers.settings.reserve.guest:settings_root_text")


def of_caps(caps) -> BotRole:
    """Словарь роли по возможностям сборки агента (ответ на привет): шлюз — по `gateway`
    (шлюз гостевым экземпляром не бывает), гостевой экземпляр — по `guest`, иначе основной бот.
    По сборке, а не по окружению процесса."""
    have = frozenset(caps)
    if "gateway" in have:
        return GATEWAY
    return GUEST if "guest" in have else MAIN


def _event_agent() -> Any:
    """Клиент агента текущего события (его привет несёт возможности сборки); вне события — `None`."""
    from awgbot.bot.screens import bridge
    return bridge.get("agent")


def current() -> BotRole:
    """Словарь роли бота: в событии — по возможностям агента (`of_caps`); вне события (прямой вызов,
    прежние сборки) — по роли установки, а гостевой экземпляр там не отличается от основного бота:
    его отличия вне события ведёт прежний слой (`is_guest`)."""
    agent = _event_agent()
    if agent is not None:
        return of_caps(agent.caps)
    from awgbot.common import config
    return GATEWAY if config.ROLE == "gateway" else MAIN


def is_guest(services: Any = None) -> bool:
    """Это гостевой экземпляр: в событии — по возможности `guest` в привете агента; вне события
    (обработчик позван напрямую, восстановление после перезапуска — прежние сборки) — признак
    прежнего слоя `services.guest`."""
    agent = _event_agent()
    if agent is not None:
        return "guest" in agent.caps
    return bool(getattr(services, "guest", False))
