"""resets.py — месячные сбросы лимитов: прежнее имя над модулем трафика агента
(сброс — у него) и уведомления о сбросе прежними текстами."""
from __future__ import annotations

import html as _html

from awgbot.util import timeutil
from awgbot.domain.services.types import Notification
from awgbot.proto import events as ev

from awgbot.domain.notices.traffic import _gb_limit, _reset_client_text, _reset_friend_text


class ResetsMixin:
    # ── Сбросы ───────────────────────────────────────────────────────────────

    def reset_monthly_traffic(self, ym: str | None = None) -> list["Notification"] | None:
        """1-е число: обнулить месячные счётчики + доп.квоту + трафик-метки, и
        снять причину TRAFFIC со всех пользователей и устройств (разблокировать, если
        не осталось других причин). Причину EXPIRY НЕ трогаем — подписка живёт
        своим циклом. Возвращает уведомления о сбросе (профилям и друзьям);
        безлимитные позиции не показываем, пустые уведомления не шлём.

        ym — месяц сброса (задание): отметка last_monthly_reset проверяется в
        той же транзакции, что сброс и запись отметки; месяц уже сброшен (крон
        и догон на старте сошлись) — None, второго сброса и рассылки нет. Без
        ym — прямой сброс без проверки, отметка — текущий месяц."""
        traffic = self.agent.traffic
        reset = traffic.month_reset_direct if ym is None else traffic.month_reset
        report = reset(ym or timeutil.now().strftime("%Y-%m"))
        if report is None:
            return None
        notes: list[Notification] = []
        for t in report.tell:
            devs = [d for d in (self.db.get_device(i) for i in t.devices) if d is not None]
            lines = [f"{_html.escape(d.name, quote=False)} — {_gb_limit(int(d.traffic_limit))}" for d in devs]
            if t.to == "owner":
                client = self.db.get_client(t.profile)
                if client is not None and client.tg_id:
                    notes.append(Notification(client.tg_id, _reset_client_text(int(t.limit or 0), lines),
                                              kind=ev.evt_traffic_month_reset))
            elif devs:
                notes.append(Notification(devs[0].friend_tg_id, _reset_friend_text(lines), kind=ev.evt_traffic_month_reset))
        return notes
