"""panel.py — клавиатура экрана «🇷🇺 РФ-доступ»: отметки устройств субъекта (выбор, а не состояние), «Все
устройства», вход в свои сайты, «✅ Применить» при отличии от сохранённого и выход — параметром."""
from __future__ import annotations

from collections.abc import Collection

from aiogram.types import InlineKeyboardMarkup

from awgbot.bot import ui
from awgbot.bot.callbacks import RoutingCB
from awgbot.render.rfaccess import panel as words
from awgbot.render.rfaccess.terms import ADD_SITE
from awgbot.render.textfmt.atoms import tick

SCREEN = "rtpanel"                      # имя списка у листания


def panel_kb(profile: int, rows: list[tuple[int, str]], marks: dict[int, bool], *, dirty: bool, n_domains: int,
             back: ui.Button, page: int, locked: Collection[int] = ()) -> InlineKeyboardMarkup:
    """`rows` — (устройство, подпись) по порядку субъекта; отметка — из `marks`; `locked` в «Все устройства» не
    входят: галочка — по тем, кого нажатие изменит."""
    def entry(_i: int, row: tuple[int, str]) -> ui.Button:
        return (f"{tick(marks.get(row[0], False))} {row[1]}", RoutingCB(action="dev", ref=row[0]))
    own = [v for k, v in marks.items() if k not in locked]
    every = (f"{tick(all(own))} {words.ALL_DEVICES}", RoutingCB(action="all", ref=profile))
    return ui.rows(
        *ui.paged(rows, page, static=3 if rows else 2, screen=SCREEN, ref=profile,
                  back=RoutingCB(action="page", ref=profile).pack(), button=entry),
        every if rows and own else None,
        [(ADD_SITE, RoutingCB(action="add", ref=profile, tag="panel")),
         (words.sites_label(n_domains), RoutingCB(action="sites", ref=profile))],
        [(words.APPLY, RoutingCB(action="apply", ref=profile)), back] if dirty else [back])


__all__ = ["SCREEN", "panel_kb"]
