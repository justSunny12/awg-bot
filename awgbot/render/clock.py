"""clock.py — часы показа: пояс и опорный момент «сейчас» — значение, а не состояние модуля.

Все форматтеры времени `render` — функции от `Clock` (первый аргумент) либо методы-обёртки ниже над
`render/moment.py`; модульного пояса и чтений `datetime.now` в `render` нет (сторож
`tests/unit/test_arch_down_render.py`). Один `Clock` создаётся на событие Telegram, на событие очереди и на письмо
— это и есть «один опорный момент» экрана. Откуда пояс: бот — `settings.zone()` (после привета и по сигналу
`sig_settings_changed`; последний известный — в `meta` хранилища); письмо агента — его настройка пояса.

Пояс хранения и запись моментов (`STORE_TZ`, `to_iso`, `now_iso`) — не показ: они у ядра агента; арифметика
периодов (`add_period`, `remaining_seconds`, `ceil_days`) — правило `subscription`, бот получает готовые поля.
Правила показа — проектные: год двумя цифрами и только если не текущий; секунды не показываются, если 00; ввод
даты — `ДД.ММ.ГГГГ ЧЧ:ММ` (во вводимой части — всегда полностью).

Даты богатых экранов (`tg_dt`, `tg_d`, `tg_r`) — рядом с прежними, а не вместо них: всплывашки, кнопки и подписи
на клавиатуре пояса смотрящего не знают, им — прежний текст. Кому дату рисует сам Telegram (`viewer`), решает тот,
кто создаёт часы события, а не экран.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone, tzinfo
from typing import Final

from awgbot.proto.types import Moment
from awgbot.render import moment as _m
from awgbot.render.textfmt.rich import when
from awgbot.render.timeutil.fmt import age_ago, fmt_remaining_short

YEARS: Final = (2000, 2199)                      # годы, в которых ввод даты — дата, а не опечатка
INFINITY: Final = "∞"                            # конец бессрочного периода
TG_AHEAD_S: Final = 1098 * 86400                 # дальше этого вперёд Telegram момент не рисует — текстом
# живое время моложе минуты Telegram считает секундами, а править сообщение по таймеру нельзя (правка закрывает
# раскрытый блок): момент уходит на минуту назад — сразу «1 минуту назад», ценой до минуты вперёд
FRESH_S: Final = 60
# ввод — стенные часы пояса показа; секунды — только как их показывает `fmt_input` (ненулевые), хвост метки
# пояса — как его копирует человек из приглашения вместе с вводимой частью, а приглашение даты без времени не
# показывает; дата без времени — короткий ввод «с начала дня»; день, месяц и поля времени — одной или двумя цифрами,
# как их принимал прежний ввод (`strptime`)
_INPUT: Final = re.compile(r"(\d{1,2}\.\d{1,2}\.\d{4})(?: (\d{1,2}:\d{1,2}(?::\d{1,2})?)(?: \((UTC[^)]*)\))?)?")


@dataclass(frozen=True)
class Clock:
    tz: tzinfo
    now: datetime                                # осведомлённый момент «сейчас» этого показа
    # даты со временем и без рисует Telegram в поясе смотрящего; иначе — текст в поясе `tz` (администратор вводит
    # и планирует в поясе сервера, ему даты — в нём)
    viewer: bool = False

    def _at(self, at: Moment) -> datetime:
        return _m.parse_iso(at, self.tz)

    def dt(self, at: Moment) -> str:
        """«12.10 18:00 (UTC+5)» (год — только не текущий)."""
        return _m.fmt_dt_ui(self._at(at), self.tz, self.now)

    def date(self, at: Moment) -> str:
        """«12.10» / «12.10.25»."""
        return _m.fmt_date_ui(self._at(at), self.tz, self.now)

    def clock(self, at: Moment) -> str:
        """«18:00 (UTC+5)»."""
        return _m.fmt_clock_ui(self._at(at), self.tz)

    def dt_bare(self, at: Moment) -> str:
        """«12.10 18:00» — без метки пояса: для строки под другой датой, которая её несёт."""
        return _m.fmt_dt_ui(self._at(at), self.tz, self.now, label=False)

    def clock_bare(self, at: Moment) -> str:
        """«18:00» — без метки пояса: для строки под другой датой, которая её несёт."""
        return _m.fmt_clock_ui(self._at(at), self.tz, label=False)

    def end(self, at: Moment | None) -> str:
        """Конец периода словами показа; `None` — «∞»."""
        if at is None:
            return INFINITY
        return _m.fmt_end_ui(self._at(at), self.tz, self.now)

    def end_bare(self, at: Moment) -> str:
        """То же без метки пояса."""
        return _m.fmt_end_ui(self._at(at), self.tz, self.now, label=False)

    def period(self, start: Moment, end: Moment) -> str:
        """«15.09 → 15.10 12:00 (UTC+5)» — период со временем конца; границы в разных годах — год у обеих."""
        a, b = self._at(start), self._at(end)
        apart = a.year != b.year
        since = _m.fmt_date_yy(a, self.tz) if apart else self.date(start)
        return f"{since} → {_m.fmt_dt_ui(b, self.tz, self.now, year=apart)}"

    def after(self, seconds: int) -> Moment:
        """Момент через `seconds` секунд от «сейчас» этого показа."""
        return Moment((self.now + timedelta(seconds=seconds)).isoformat(timespec="seconds"))

    def tg_dt(self, at: Moment) -> str:
        """Дата со временем богатого экрана: в поясе смотрящего — тегом, иначе «12.10 18:00» в поясе показа."""
        text = self.dt_bare(at)
        return self._tg(at, "dt", text) if self.viewer else text

    def tg_d(self, at: Moment) -> str:
        """Дата без времени богатого экрана: в поясе смотрящего — тегом, иначе «12.10» в поясе показа."""
        text = self.date(at)
        return self._tg(at, "d", text) if self.viewer else text

    def tg_r(self, at: Moment) -> str:
        """Живое время богатого экрана — всем ролям: «2 часа назад», «через 3 дня»; Telegram обновляет его сам.
        Моложе минуты в прошлом — минутой раньше."""
        moment = self._at(at)
        age = (self.now - moment).total_seconds()
        return self._tg(at, "r", self.dt_bare(at), shift=FRESH_S if 0 <= age < FRESH_S else 0)

    def _tg(self, at: Moment, fmt: str, text: str, *, shift: int = 0) -> str:
        unix = int(self._at(at).timestamp()) - shift
        if not 0 < unix <= self.now.timestamp() + TG_AHEAD_S:
            return text
        return when(unix, fmt, text)

    def ago(self, at: Moment) -> str:
        """Сколько прошло до «сейчас» — словами показа («5 мин назад»)."""
        return age_ago(int(self.elapsed(at)))

    def elapsed(self, at: Moment) -> float:
        """Секунд от `at` до «сейчас» этого показа."""
        return (self.now - self._at(at)).total_seconds()

    def remaining(self, seconds: int) -> str:
        """Остаток словами показа по готовым секундам владельца (`Sub.left_s`, `Pause.frozen_s`)."""
        return fmt_remaining_short(seconds)

    def label(self) -> str:
        """Метка пояса показа: «UTC+5»."""
        return _m.tz_label(self.now, self.tz)

    def fmt_input(self, at: Moment | None) -> str:
        """Вводимая часть приглашения: «`15.09.2026 12:00`» — в форме ввода; секунды — только ненулевые (`parse_input`
        вернёт тот же момент). `None` — пусто: текущего значения нет."""
        if at is None:
            return ""
        wall = self._at(at)
        text = wall.strftime("%d.%m.%Y %H:%M") + (wall.strftime(":%S") if wall.second else "")
        return f"<code>{text}</code>"

    def parse_input(self, text: str) -> Moment | None:
        """Ввод в поясе показа → момент; не по форме — `None`. Три формы: `ДД.ММ.ГГГГ ЧЧ:ММ:СС`,
        `ДД.ММ.ГГГГ ЧЧ:ММ` и `ДД.ММ.ГГГГ` (недостающее время — нули: полночь). Принимается и то, что человек
        копирует из приглашения: метка пояса после времени — только метка этого пояса в этот момент (чужая — не
        по форме: момент вышел бы другим); после даты без времени метка — не по форме."""
        found = _INPUT.fullmatch(" ".join(text.split()))
        if found is None:
            return None
        day, time, label = found.groups()
        if time is None:
            raw, fmt = day, "%d.%m.%Y"
        else:
            raw, fmt = f"{day} {time}", "%d.%m.%Y %H:%M:%S" if time.count(":") == 2 else "%d.%m.%Y %H:%M"
        try:
            wall = datetime.strptime(raw, fmt)
        except ValueError:
            return None
        if not YEARS[0] <= wall.year <= YEARS[1]:         # опечатка в годе: у краёв календаря не сложить и дня
            return None
        # fold=0: повторный час — первое из двух, пропавший (и полночь дня, где переход в полночь) — по смещению
        # до перехода, то есть вперёд на величину перехода; круг через UTC даёт настоящие стенные часы момента
        at = wall.replace(tzinfo=self.tz).astimezone(timezone.utc).astimezone(self.tz)
        if label is not None and label != _m.tz_label(at, self.tz):
            return None
        return Moment(at.astimezone(_m.STORE_TZ).isoformat(timespec="seconds"))

    def quiet(self, start_hour: int, end_hour: int) -> bool:
        """«Сейчас» в тихих часах (окно может переходить через полночь; начало равно концу — окна нет)."""
        hour = self.now.astimezone(self.tz).hour
        if start_hour == end_hour:
            return False
        if start_hour < end_hour:
            return start_hour <= hour < end_hour
        return hour >= start_hour or hour < end_hour


__all__ = ["Clock", "FRESH_S", "INFINITY", "TG_AHEAD_S"]
