"""route.py — пути гайда: варианты подключения, куда ведёт последний шаг установки, выход в меню роли.

Вариант подключения едет в кнопках шагов (`GuideCB.guide`), а не в памяти диалога: шаг переживает перезапуск. После
iPhone / iPad — `connect_apple` (в конце — «🎛 VPN в шторку»); Mac — не iOS, шторки у него нет. Выбор готового
устройства ведёт в обычный вариант и после iPhone / iPad: так было всегда.

Гайд, открытый у устройства, помнит его во всех своих кнопках (`GuideCB.dev`), а из-под выданного кода — и вид выдачи
(`GuideCB.kind`): выбирать устройство второй раз не из чего, а выданный код второй раз не нужен. После установки такой
гайд ведёт сразу к выдаче этого устройства или, когда код уже выдан, к «📶 Подключаемся» (`GIVEN` у той же
платформы). Номер варианта (`ref_of`) — для экрана
реестра: «✖️ Отмена» приглашения к имени возвращает на тот же вариант."""
from __future__ import annotations

from typing import Final

from awgbot.bot import ui
from awgbot.bot.callbacks import FriendCB, GuideCB, HelpCB, Menu

CONNECT: Final = "connect"
CONNECT_APPLE: Final = "connect_apple"
TOGGLE: Final = "toggle"
VARIANTS: Final = (CONNECT, CONNECT_APPLE)
PLATFORMS: Final = ("apple", "android", "windows", "mac")
NEXT: Final = {"apple": CONNECT_APPLE, "android": CONNECT, "windows": CONNECT, "mac": CONNECT}
INSTALLED: Final = {"android": 0}                   # шаг с «✅ Установил» — сразу к подключению
ROOT: Final = "root"                                # выбор платформы у известного устройства
GIVEN: Final = 99                                   # номер шага «код выше — подключаемся»: шагов установки столько не бывает
PICK: Final = "gen_guide"                           # действие кнопки устройства в выборе


def ref_of(variant: str) -> int:
    return VARIANTS.index(variant) if variant in VARIANTS else 0


def variant_of(ref: int) -> str:
    return VARIANTS[ref] if 0 <= ref < len(VARIANTS) else CONNECT


def root(device: int = 0, kind: str = "") -> ui.Cb:
    """«❓ Как подключить»: у известного устройства — с ним и видом уже выданного кода."""
    return GuideCB(guide=ROOT, dev=device, kind=kind) if device else HelpCB(platform=ROOT)


def platform(name: str, device: int = 0, kind: str = "") -> ui.Cb:
    """Первый шаг гайда платформы."""
    return GuideCB(guide=name, dev=device, kind=kind) if device else HelpCB(platform=name)


def after(guide: str, device: int, kind: str) -> GuideCB:
    """Куда после установки приложения."""
    if device and kind:
        return GuideCB(guide=guide, step=GIVEN, dev=device, kind=kind)
    return GuideCB(guide=NEXT[guide], step=1 if device else 0, dev=device)


def menu(guest: bool) -> ui.Cb:
    """Главная роли: у гостя своя."""
    return FriendCB(action="refresh") if guest else Menu(action="main")


def home(guest: bool) -> ui.Button:
    return ui.home(menu(guest))


__all__ = ["CONNECT", "CONNECT_APPLE", "GIVEN", "INSTALLED", "NEXT", "PICK", "PLATFORMS", "ROOT", "TOGGLE", "VARIANTS", "after", "home",
           "menu", "platform", "ref_of", "root", "variant_of"]
