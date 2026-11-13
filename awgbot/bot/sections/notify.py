"""«🔔 Уведомления»: тихие часы и их границы, алерты хоста и пороги (у роли с
порогом температуры — четыре кнопки по две в ряд), аварии на e-mail; у роли с
подразделом «👥 События» — кнопка в него.

Значения экран читает одной операцией модуля настроек агента до сборки текста и
клавиатуры (`screen`) и отдаёт им снимок; без снимка текст и клавиатура читают
файлы настроек сами, как прежде."""
from __future__ import annotations

from typing import Callable

from aiogram.types import InlineKeyboardMarkup

from awgbot.bot import texts
from awgbot.bot import ui
from awgbot.common import settings
from awgbot.render import timeutil

from . import conf as _conf
from ._kb import _chk, back_button

ID, LABEL, BACK = "notify", "🔔 Уведомления", "root"
KEYS = ("quiet_hours.quiet_hours_enabled", "quiet_hours.quiet_hours_start", "quiet_hours.quiet_hours_end",
        "resource_alerts.enabled", "resource_alerts.thresholds_percent.cpu",
        "resource_alerts.thresholds_percent.ram", "resource_alerts.thresholds_percent.disk",
        "notifications.email_fallback", "app.gateway.temp_alert_c")
HOUR = "час"          # единица-признак: значение показывается как «20:00», ввод — час от 0 до 23
BOUNDS = {
    "quiet_hours.quiet_hours_start": (0, 23, "Начало тихих часов", HOUR),
    "quiet_hours.quiet_hours_end": (0, 23, "Конец тихих часов", HOUR),
    "resource_alerts.thresholds_percent.cpu": (1, 100, "Порог CPU", "%"),
    "resource_alerts.thresholds_percent.ram": (1, 100, "Порог RAM", "%"),
    "resource_alerts.thresholds_percent.disk": (1, 100, "Порог диска", "%"),
    "app.gateway.temp_alert_c": (40, 100, "Порог температуры", "°C"),
}
DEFAULTS = {
    "quiet_hours.quiet_hours_enabled": True, "quiet_hours.quiet_hours_start": 20, "quiet_hours.quiet_hours_end": 7,
    "resource_alerts.enabled": True, "resource_alerts.thresholds_percent.cpu": 80,
    "resource_alerts.thresholds_percent.ram": 80, "resource_alerts.thresholds_percent.disk": 80,
    "notifications.email_fallback": False, "app.gateway.temp_alert_c": 75,
}
CYCLES: dict = {}
ACTIONS: dict = {}


def _int(key: str) -> int:
    return settings.get_int(key, DEFAULTS[key])


def _bool(key: str) -> bool:
    return settings.get_bool(key, DEFAULTS[key])


def readers(held: "_conf.Conf | None" = None) -> tuple[Callable[[str], int], Callable[[str], bool]]:
    """(число, тумблер) ключа раздела с его умолчанием: из снимка экрана `held`; без снимка —
    из файлов настроек (`_int`, `_bool`)."""
    if held is None:
        return _int, _bool
    return (lambda key: held.get_int(key, DEFAULTS[key])), (lambda key: held.get_bool(key, DEFAULTS[key]))


def text(br, held: "_conf.Conf | None" = None) -> str:
    return texts.settings_notify_text(br, held)


def keyboard(br, held: "_conf.Conf | None" = None) -> InlineKeyboardMarkup:
    """`held` — снимок значений, прочитанный экраном; без него — файлы настроек."""
    from . import available
    _int, _bool = readers(held)
    qh = _bool("quiet_hours.quiet_hours_enabled")
    ra = _bool("resource_alerts.enabled")
    cpu = (f"CPU {_int('resource_alerts.thresholds_percent.cpu')}%", br.cb.pack(ID, "edit", "resource_alerts.thresholds_percent.cpu"))
    ram = (f"RAM {_int('resource_alerts.thresholds_percent.ram')}%", br.cb.pack(ID, "edit", "resource_alerts.thresholds_percent.ram"))
    disk = (f"Диск {_int('resource_alerts.thresholds_percent.disk')}%", br.cb.pack(ID, "edit", "resource_alerts.thresholds_percent.disk"))
    temp = (f"{_int(br.keys.temp_alert)} °C", br.cb.pack(ID, "edit", br.keys.temp_alert)) if br.keys.temp_alert else None
    mail = (f"{_chk(_bool('notifications.email_fallback'))} Аварии на e-mail",
            br.cb.pack(ID, "toggle", "notifications.email_fallback"))
    events = available(br, "ncl")           # подраздел событий — рядом с тумблером; «Назад» всегда своим рядом
    tail = ("👥 События", br.cb.pack("ncl")) if events else None
    return ui.rows(
        (f"{_chk(qh)} Тихие часы", br.cb.pack(ID, "toggle", "quiet_hours.quiet_hours_enabled")),
        # кнопки — без метки пояса: она в тексте раздела, а в ряду из двух не влезла бы
        [("С " + timeutil.fmt_hour_ui(_int("quiet_hours.quiet_hours_start"), label=False),
          br.cb.pack(ID, "edit", "quiet_hours.quiet_hours_start")),
         ("До " + timeutil.fmt_hour_ui(_int("quiet_hours.quiet_hours_end"), label=False),
          br.cb.pack(ID, "edit", "quiet_hours.quiet_hours_end"))] if qh else None,
        (f"{_chk(ra)} Алерты хоста", br.cb.pack(ID, "toggle", "resource_alerts.enabled")),
        [cpu, ram, disk] if ra else None,
        # порог температуры (у агента) — рядом с тумблером почты, как пороги у основного бота
        [temp, mail, tail] if (ra and temp) else [mail, tail],
        back_button(br))


async def screen(br, services, key: str = ""):
    held = await _conf.read(services, KEYS)
    return text(br, held), keyboard(br, held)
