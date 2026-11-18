"""clock.py — часы показа: пояс и опорный момент «сейчас» — значение, а не состояние модуля.

Все форматтеры времени `render` — функции от `Clock` (первый аргумент) либо методы-обёртки ниже над
`render/moment.py`; модульного пояса (`render/timeutil.TZ`) и чтений `datetime.now` в `render` нет (сторож
`tests/unit/test_arch_down_render.py`). Один `Clock` создаётся на событие Telegram, на событие очереди и на письмо
— это и есть «один опорный момент» экрана. Откуда пояс: бот — `settings.zone()` (после привета и по сигналу
`sig_settings_changed`; последний известный — в `meta` хранилища); письмо агента — его настройка пояса.

Пояс хранения и запись моментов (`STORE_TZ`, `to_iso`, `now_iso`) — не показ: они у ядра агента; арифметика
периодов (`add_period`, `remaining_seconds`, `ceil_days`) — правило `subscription`, бот получает готовые поля.
Правила показа — проектные: год двумя цифрами и только если не текущий; секунды не показываются, если 00; ввод
даты — `ДД.ММ.ГГГГ ЧЧ:ММ` (во вводимой части — всегда полностью).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, tzinfo

from awgbot.proto.types import Moment


@dataclass(frozen=True)
class Clock:
    tz: tzinfo
    now: datetime                                # осведомлённый момент «сейчас» этого показа

    def dt(self, at: Moment) -> str:
        """«12.10 18:00» (год — только не текущий)."""
        ...

    def date(self, at: Moment) -> str:
        """«12.10» / «12.10.25»."""
        ...

    def clock(self, at: Moment) -> str:
        """«18:00»."""
        ...

    def end(self, at: Moment | None) -> str:
        """Конец периода словами показа; `None` — «∞»."""
        ...

    def ago(self, at: Moment) -> str:
        """Сколько прошло до «сейчас» — словами показа («5 мин назад»)."""
        ...

    def remaining(self, seconds: int) -> str:
        """Остаток словами показа по готовым секундам владельца (`Sub.left_s`, `Pause.frozen_s`)."""
        ...

    def label(self) -> str:
        """Метка пояса показа: «UTC+5»."""
        ...

    def fmt_input(self, at: Moment | None) -> str:
        """Вводимая часть приглашения: «`15.09.2026 12:00` (UTC+5)»."""
        ...

    def parse_input(self, text: str) -> Moment | None:
        """Ввод `ДД.ММ.ГГГГ ЧЧ:ММ` в поясе показа → момент; не по форме — `None`."""
        ...

    def quiet(self, start_hour: int, end_hour: int) -> bool:
        """«Сейчас» в тихих часах (окно может переходить через полночь)."""
        ...


__all__ = ["Clock"]
