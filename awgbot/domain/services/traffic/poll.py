"""poll.py — опрос трафика и учёт РФ-трафика: прежние имена над модулем трафика
агента (опрос, замок опроса, дельты и учёт — у него). Здесь — поздравление
с переездом по устройствам, впервые вышедшим на связь, и линки учёта: их
состав — у слотов шлюзов и пары серверов, модулю они приходят портом."""
from __future__ import annotations

from awgbot.common import config
from awgbot.domain.services.types import Notification


class PollMixin:
    # ── Опрос трафика (поток 4) ──────────────────────────────────────────────

    def poll_traffic(self) -> list:
        """Опрос трафика (замок опроса — у модуля): второй вызывающий ждёт конца
        первого. Ответ — поздравления тем, чьё устройство только что впервые
        вышло на связь на новом интерфейсе: обычно первое рукопожатие ловит
        частый такт переезда, опрос — страховка, он ходит по всем интерфейсам."""
        greetings: list[Notification] = []
        for device_id in self.agent.traffic.poll().first_seen:
            dev = self.db.get_device(device_id)
            note = self.migration_greeting(dev) if dev is not None else None
            if note is not None:
                greetings.append(note)
        return greetings

    # ── учёт РФ-трафика ──────────────────────────────────────────────────────

    def _rf_pair_peer4(self) -> str:
        """Адрес второй стороны в линке пары — счётчики РФ-доступа через второй сервер; пусто — пары нет."""
        if not hasattr(self, "reserve_paired") or not self.reserve_paired():
            return ""
        try:
            from awgbot.infra.routing import rfpeer as rfp
            return str(rfp.pair_conf().get("peer4") or "")
        except Exception:                                     # noqa: BLE001
            return ""

    def rf_links(self) -> list[str]:
        """Линки шлюзов из БД плюс интерфейс из конфига; пусто — учёта нет."""
        out: list[str] = []
        for g in self.db.gateways():
            if g.link_if and g.link_if not in out:
                out.append(g.link_if)
        base = config.ROUTING_GW_INTERFACE
        if base and base not in out:
            out.append(base)
        if out and hasattr(self, "reserve_paired") and self.reserve_paired():
            out.append("awgpair")                             # РФ-доступ через второй сервер — тоже РФ-трафик пользователей
        return out

    def rf_month_total(self) -> dict:
        """Итог РФ-трафика сервера за месяц: {rx, tx, error} — только из state."""
        traffic = self.agent.traffic
        server = traffic.month_total().rf_server
        return {"rx": int(server.rx), "tx": int(server.tx), "error": traffic.rf_shown().error}

    def rf_enabled(self) -> bool:
        """Функция РФ-доступа развёрнута и включена — условие показа строк РФ
        (главная, карточки, списки); самопроверка обвязки в него не входит:
        сломанная обвязка — ровно тот случай, когда видеть «0 ГБ» полезно."""
        return self.agent.traffic.rf_shown().enabled

    def rf_line_visible(self) -> bool:
        """Строка РФ-трафика на главной: функция включена — всегда; выключена —
        только пока в месяце есть РФ-трафик."""
        return self.agent.traffic.rf_shown().visible
