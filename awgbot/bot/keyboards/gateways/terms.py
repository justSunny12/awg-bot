"""terms.py — кнопки, общие экранам шлюзов: данные нажатия по шлюзу, двери между экранами, шаги пути, виды экранов.

Действие в данных кнопки и вид в реестре экранов — разные имена: кнопка открывает экран своим обработчиком, а вид зовут
те, кто возвращается на экран без нажатия (ввод, отмена, исход действия). Соседний экран называют здешней функцией: его
модуль клавиатур не берут.
"""
from __future__ import annotations

from typing import Final

from awgbot.bot import ui
from awgbot.bot.callbacks import GwSlotCB, SetCB
from awgbot.bot.keyboards.bar import steps
from awgbot.bot.keyboards.settings.terms import GATEWAYS
from awgbot.bot.keyboards.settings.terms import kind as section_kind
from awgbot.bot.middleware import ADMIN
from awgbot.render.gateways import terms as words
from awgbot.render.textfmt.fit import Step

# разделы в данных кнопок (`SetCB.sec`): корень, параметры доступа, кому он разрешён
ROOT: Final = GATEWAYS
PARAMS: Final = "rt_params"
USERS: Final = "rt_users"

# экраны шлюза: действие кнопки (`GwSlotCB.action`)
CARD: Final = "card"
SETUP: Final = "edit"
HEALTH: Final = "health"
SSH: Final = "ssh"
VPN: Final = "vpn"
ROUTER: Final = "router"
NETS: Final = "nets"                       # адреса подсетей в туннеле списком
DRIFT: Final = "drift"
PEERS: Final = "peers"                     # связь подсетей всех шлюзов; слота нет
SWITCH_ASK: Final = "switch_ask"
# откуда спросили о переводе трафика (`val`): из списка шлюзов и с главной; иначе — с карточки
FROM_LIST: Final = "l"

# виды реестра экранов; параметр — слот
LIST_KIND: Final = section_kind(ROOT)      # слота нет
CARD_KIND: Final = "gw"                    # на него же ведут ссылки сообщений
SETUP_KIND: Final = "gw_setup"
HEALTH_KIND: Final = "gw_health"
SSH_KIND: Final = "gw_ssh"
VPN_KIND: Final = "gw_vpn"


def at(action: str, slot: int, val: str = "") -> GwSlotCB:
    """Данные кнопки по шлюзу."""
    return GwSlotCB(action=action, slot=slot, val=val)


def word(label: str, action: str, slot: int, val: str = "") -> str:
    """Слово-кнопка в таблице; `label` — простой текст."""
    return ui.word(label, at(action, slot, val))


def root() -> SetCB:
    return SetCB(sec=ROOT)


def path(gateways: bool = True) -> tuple[Step, ...]:
    """Путь до экранов под «Шлюзами». Шлюзов нет — их корень стоит под «Настройками», как и в панели."""
    if gateways:
        return steps(ADMIN, "gateways")
    return *steps(ADMIN, "settings"), Step(words.HERE, root().pack())


def path_of(slot: int, name: str, *above: tuple[str, str]) -> tuple[Step, ...]:
    """Путь до экрана шлюза: «Шлюзы», сам шлюз (`name` — простой текст) и экраны над нынешним — (действие, подпись)."""
    return *path(), Step(name, at(CARD, slot).pack()), *(Step(label, at(action, slot).pack()) for action, label in above)


__all__ = ["CARD", "CARD_KIND", "DRIFT", "FROM_LIST", "HEALTH", "HEALTH_KIND", "LIST_KIND", "NETS", "PARAMS", "PEERS", "ROOT",
           "ROUTER", "SETUP", "SETUP_KIND", "SSH", "SSH_KIND", "SWITCH_ASK", "USERS", "VPN", "VPN_KIND", "at", "path",
           "path_of", "root", "word"]
