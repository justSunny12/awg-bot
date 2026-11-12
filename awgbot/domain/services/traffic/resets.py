"""resets.py — месячные сбросы лимитов: прежнее имя над модулем трафика агента
(сброс — у него) и события о сбросе."""
from __future__ import annotations

from awgbot.util import timeutil
from awgbot.proto import events as ev


class ResetsMixin:
    # ── Сбросы ───────────────────────────────────────────────────────────────

    def reset_monthly_traffic(self, ym: str | None = None) -> list | None:
        """1-е число: обнулить месячные счётчики + доп.квоту + трафик-метки, и
        снять причину TRAFFIC со всех пользователей и устройств (разблокировать, если
        не осталось других причин). Причину EXPIRY НЕ трогаем — подписка живёт
        своим циклом. О сбросе — событиями (профилям и друзьям): безлимитные
        позиции не показываем, пустых не выпускаем; ответ — пустой список.

        ym — месяц сброса (задание): отметка last_monthly_reset проверяется в
        той же транзакции, что сброс и запись отметки; месяц уже сброшен (крон
        и догон на старте сошлись) — None, второго сброса и событий нет. Без
        ym — прямой сброс без проверки, отметка — текущий месяц."""
        traffic = self.agent.traffic
        reset = traffic.month_reset_direct if ym is None else traffic.month_reset
        report = reset(ym or timeutil.now().strftime("%Y-%m"))
        if report is None:
            return None
        from awgbot.domain.services import eventto
        for t in report.tell:
            devs = [d for d in (self.db.get_device(i) for i in t.devices) if d is not None]
            fields: dict = {"devices": [eventto.ref(d) for d in devs],
                            "device_limits": [int(d.traffic_limit) for d in devs]}
            if t.to == "owner":
                client = self.db.get_client(t.profile)
                to = eventto.user(self, client)
                if to is not None:
                    fields.update(profile=eventto.ref(client), limit=int(t.limit or 0))
                    self.agent.events.emit(ev.evt_traffic_month_reset, "", fields, to=[to])
            elif devs:
                to = eventto.holder(self, devs[0])
                if to is not None:
                    self.agent.events.emit(ev.evt_traffic_month_reset, "", fields, to=[to])
        return []
