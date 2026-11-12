"""interface.py — тексты событий интерфейса AWG: конфиг правили мимо бота
(пир пропал, чужой пир), служба AWG легла, не поднимается, снова в строю.

Слова те же, что у прежних строк (`domain/services/reconcile`,
`bot/texts/common`, `domain/services/health`): там они теперь берутся отсюда.
"""
from __future__ import annotations

from awgbot.proto import events as ev
from awgbot.render.events import Shown, template
from awgbot.render.words import esc, link, name_of, num, text

# Пир, которого нет в БД. Создавать пиры больше некому, кроме бота, — значит это
# либо ручная правка конфига, либо чужое вмешательство. Тревога, а не находка.
TXT_UNKNOWN_PEER = ("🚨 Чужой пир в конфиге сервера: <code>{ip}</code> — в карантине. Пиры создаёт "
                    "только бот: это ручная правка конфига или чужое вмешательство")
# Пир исчез из конфига, а запись в БД осталась: сам бот так не удаляет —
# он снимает пира и строку разом. Значит конфиг правили мимо бота.
TXT_PEER_GONE = ("Устройство «{name}» профиля {client} пропало из конфига сервера — бот его "
                 "не удалял. Запись убрана, чтобы база сошлась с сервером")
TXT_FRIEND_DEVICE_GONE = ("🗑 Устройство, которым ты пользовался, удалено владельцем — "
                          "VPN на нём больше не работает")

HB_SERVER_DOWN = "🔴 Сервис AWG недоступен — <code>awg</code> не отвечает"
HB_SERVER_UP = "🟢 Сервис AWG снова в строю"


def service_stayed_down(minutes: int) -> str:
    return (f"🚨 VPN-сервис не поднимается уже более {minutes} мин. "
            "Требуется вмешательство")


@template(ev.evt_interface_config_changed_outside, variants=["peer_gone"], roles=["admin"])
def _peer_gone(s: Shown) -> str:
    profile = s.fields["profile"]
    return TXT_PEER_GONE.format(name=esc(text(s, "device")), client=link("profile", profile, esc(name_of(profile))))


@template(ev.evt_interface_config_changed_outside, variants=["peer_gone"], roles=["holder"])
def _peer_gone_holder(s: Shown) -> str:
    return TXT_FRIEND_DEVICE_GONE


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
