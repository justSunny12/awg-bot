"""interface.py — тексты событий интерфейса AWG: чужой пир в конфиге, служба
AWG легла, не поднимается, снова в строю.

Слова те же, что у прежних строк (`domain/services/reconcile`,
`bot/texts/common`, `domain/services/health`): там они теперь берутся отсюда.
"""
from __future__ import annotations

from awgbot.proto import events as ev
from awgbot.render.events import Shown, template
from awgbot.render.words import num, text

# Пир, которого нет в БД. Создавать пиры больше некому, кроме бота, — значит это
# либо ручная правка конфига, либо чужое вмешательство. Тревога, а не находка.
TXT_UNKNOWN_PEER = ("🚨 Чужой пир в конфиге сервера: <code>{ip}</code> — в карантине. Пиры создаёт "
                    "только бот: это ручная правка конфига или чужое вмешательство")

HB_SERVER_DOWN = "🔴 Сервис AWG недоступен — <code>awg</code> не отвечает"
HB_SERVER_UP = "🟢 Сервис AWG снова в строю"


def service_stayed_down(minutes: int) -> str:
    return (f"🚨 VPN-сервис не поднимается уже более {minutes} мин. "
            "Требуется вмешательство")


@template(ev.evt_interface_foreign_peer_found)
def _foreign(s: Shown) -> str:
    return TXT_UNKNOWN_PEER.format(ip=text(s, "address"))


@template(ev.evt_interface_service_down)
def _down(s: Shown) -> str:
    return HB_SERVER_DOWN


@template(ev.evt_interface_service_up)
def _up(s: Shown) -> str:
    return HB_SERVER_UP


@template(ev.evt_interface_service_stayed_down, variants=["loud", "calm"])     # звук — настройкой, слова одни
def _stayed_down(s: Shown) -> str:
    return service_stayed_down(num(s, "minutes"))
