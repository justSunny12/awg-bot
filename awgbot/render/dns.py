"""dns.py — тексты событий резолверов: резолвер пользователей и резолвер
администратора не отвечают и снова отвечают, предложение своего резолвера, выключенная
системная служба dnsmasq.

Слова те же, что у строк на месте выпуска (`domain/privatedns`,
`agent/slots/snapshot/smb.py`) и у экрана решения (`bot/texts/settings/server`):
там они теперь берутся отсюда.
"""
from __future__ import annotations

from typing import Iterable

from awgbot.proto import events as ev
from awgbot.render.events import Shown, template
from awgbot.render.screen import details, head
from awgbot.render.words import esc_q, items, text

PRIVATE_DNS_WHAT = (
    "Сервер умеет отвечать сам — dnsmasq на собственном адресе в туннеле — и это даёт три вещи:\n"
    "• РФ-доступ у всех, а не «через раз»: с публичным адресом Chrome и Edge молча уходят на DoH "
    "мимо сервера, список адресов РФ-доступа не наполняется, и у такого пользователя российские сайты "
    "не открываются;\n"
    "• DNS-запросы пользователей не уходят третьим лицам открытым текстом — резолвит сервер, наружу "
    "идёт уже от него, с кэшем;\n"
    "• защита от обхода через DoH и от DNS rebinding — сразу, без шлюза.\n"
    "Цена: адрес DNS вшит в каждую выданную ссылку, поэтому переход — это переезд профилей: рядом "
    "поднимется новый интерфейс, каждое устройство получит вторую конфигурацию — пользователи "
    "применят её, когда им будет удобно; прежние конфигурации продолжат работать до завершения переезда")

PRIVATE_DNS_BLOCKED_LINE = "🚚 Переехать сейчас нельзя: {reason}"
ADMIN_RESOLVER_BACK = "✅ Резолвер администратора снова отвечает"
UNIT_INACTIVE = "unit_inactive"


def private_dns_offer(target: str, blocked: str = "") -> str:
    """Экран решения (и инфобокс при старте): что даёт и как перейти; blocked —
    почему переезд сейчас невозможен (идёт другой или второй интерфейс уже
    поднят), кнопки «сейчас» нет — и сказано почему."""
    return (head("🔒 Свой DNS-резолвер", "сейчас публичный") + "\n"
            f"Свой — <code>{esc_q(target)}</code>: РФ-доступ у всех, запросы не уходят третьим лицам, защита от "
            "обхода через DoH. Цена — переезд профилей"
            + ("\n" + PRIVATE_DNS_BLOCKED_LINE.format(reason=esc_q(blocked)) if blocked else "")
            + details(PRIVATE_DNS_WHAT))


def _shown(addrs: Iterable[object]) -> str:
    return ", ".join(f"<code>{a}</code>" for a in addrs)


def resolver_restored(addrs: Iterable[object]) -> str:
    return f"🟢 Резолвер пользователей снова отвечает ({_shown(addrs)})"


def resolver_down(addrs: Iterable[object], hint: str) -> str:
    """hint — что сломано: юнит не активен (`unit_inactive`) или жив, но молчит."""
    words = ("служба awgbot-dns не активна — <code>journalctl -u awgbot-dns -o short-iso -e</code>"
             if hint == UNIT_INACTIVE else
             "служба awgbot-dns жива, но на адресе не отвечает — <code>journalctl -u awgbot-dns -o short-iso -e</code>")
    return f"🔴 <b>Резолвер пользователей не отвечает</b> ({_shown(addrs)}): у людей нет DNS. {words}"


SYSTEM_DNSMASQ_OFF = ("⚠️ Системная служба <code>dnsmasq</code> занимала порт 53 на адресе своего резолвера — "
                      "выключена и убрана из автозагрузки, DNS пользователям отвечает служба <code>awgbot-dns</code>. "
                      "Если системная служба нужна для другого, перенастрой её на другие адреса и включи снова")


def admin_resolver_down(addr: object) -> str:
    return (f"🔴 Резолвер администратора <code>{addr}</code> не отвечает — "
            "у устройств администратора нет DNS и имён SMB в туннеле")


# ── шаблоны ──────────────────────────────────────────────────────────────────

@template(ev.evt_dns_resolver_restored)
def _restored(s: Shown) -> str:
    return resolver_restored(items(s, "addresses"))


@template(ev.evt_dns_resolver_down, variants=["unit_inactive"])
def _down_unit(s: Shown) -> str:
    return resolver_down(items(s, "addresses"), UNIT_INACTIVE)


@template(ev.evt_dns_resolver_down, variants=["no_answer"])
def _down_silent(s: Shown) -> str:
    return resolver_down(items(s, "addresses"), "no_answer")


@template(ev.evt_dns_admin_resolver_down)
def _admin_down(s: Shown) -> str:
    return admin_resolver_down(text(s, "address"))


@template(ev.evt_dns_admin_resolver_restored)
def _admin_back(s: Shown) -> str:
    return ADMIN_RESOLVER_BACK


@template(ev.evt_dns_system_dnsmasq_disabled)
def _system_off(s: Shown) -> str:
    return SYSTEM_DNSMASQ_OFF


# та же служба, выключенная развёртыванием обвязки на адресе перехвата, — теми же словами
@template(ev.evt_regionalRouting_system_dnsmasq_disabled)
def _system_off_routing(s: Shown) -> str:
    return SYSTEM_DNSMASQ_OFF


@template(ev.evt_dns_private_offered)
def _offered(s: Shown) -> str:
    return private_dns_offer(text(s, "address"))
