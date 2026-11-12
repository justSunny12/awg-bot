"""tgmark.py — путь к Telegram и GitHub: маркировка диапазонов, подсети соседей.

Тела — у модуля хоста шлюза агента (`agent/gw/host/_marks.py`); здесь прежние
имена методов и наборы диапазонов (модуль берёт их у объекта сервисов).
"""

from __future__ import annotations

from awgbot.domain.gateway.agentports_host import module


class TgMarkMixin:
    """Путь к Telegram и GitHub: маркировка диапазонов, подсети соседей."""
    # ── путь к Telegram: маркировка диапазонов (этап 2) ──────────────────────

    # Диапазоны Telegram (AS62014/62041/59930/44907) — стабильны годами. Трафик
    # к ним метится 0x1 и уходит в туннель до ВПС по уже существующей политике
    # шлюза (fwmark 0x1 → table 100 → awg0): без этого агент нем — Telegram в
    # юрисдикции шлюза заблокирован. Персист — в PostUp конфига аплинка
    # шлюза; агент лишь реассертит недостающее: правило идемпотентно, и
    # автоматика здесь хуже не сделает.
    TG_RANGES = ("91.108.4.0/22", "91.108.8.0/22", "91.108.12.0/22",
                 "91.108.16.0/22", "91.108.20.0/22", "91.108.56.0/22",
                 "149.154.160.0/20", "185.76.151.0/24")
    # GitHub той же меткой в аплинк: с него агент обновляется, а в юрисдикции
    # шлюза он без туннеля недоступен. Список — как в routing-gw-setup.sh.
    GH_RANGES = ("140.82.112.0/20", "143.55.64.0/20", "185.199.108.0/22", "192.30.252.0/22")

    # память процесса, которую ведёт модуль хоста: разбор таблицы последнего тика
    # и отметка последнего реассерта (monotonic: 0.0 на свежезагруженном шлюзе
    # откладывал бы первый реассерт)
    _guard_info: dict | None = None
    _last_reassert: float = float("-inf")

    def tg_mark_missing(self, info: dict | None = None) -> list[str]:
        """Диапазоны Telegram, которых нет в set tg_nets4 таблицы."""
        return module(self, "host").tg_mark_missing(info)

    def gh_route_check(self, info: dict | None):
        """Набор gh_nets4 — отдельной проверкой от Telegram."""
        return module(self, "host").gh_route_check(info)

    def peer_nets_missing(self, info: dict | None) -> list[str] | None:
        """Чего из PEER_LAN_NETS нет в наборе peer_nets4; None — функции на этом шлюзе нет."""
        return module(self, "host").peer_nets_missing(info)

    def peer_nets_check(self, info: dict | None):
        """Подсети за другими шлюзами: набор peer_nets4 против PEER_LAN_NETS из юнита."""
        return module(self, "host").peer_nets_check(info)

    def tg_mark_ensure(self, missing: list[str] | None = None) -> int:
        """Недостающее в таблице — рестартом юнита, не чаще раза в 10 минут."""
        return module(self, "host").tg_mark_ensure(missing)
