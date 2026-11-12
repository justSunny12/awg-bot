"""broadcast.py — адресаты объявлений: владельцы выбранных профилей и
держатели их устройств. Запросы — у хранилища модуля профилей.
"""

from __future__ import annotations


class BroadcastMixin:

    # ── Адресаты объявлений ──────────────────────────────────────────────────

    def broadcast_has_friends(self, client_ids, exclude_tg_id: int) -> bool:
        """Есть ли среди адресатов активные друзья.

        Нужно только для формулировки: предупреждать про гостевой доступ, когда
        его ни у кого нет, значит приучать пропускать это предложение мимо глаз
        — и не заметить его в тот раз, когда оно важно.
        """
        ids_list = sorted({int(c) for c in (client_ids or ())})
        if not ids_list:
            return False
        return self._users.friends_beyond(ids_list, exclude_tg_id)

    def broadcast_recipients_for_clients(self, client_ids, exclude_tg_id: int,
                                         owners_only: bool = False) -> list[int]:
        """Адресаты объявления по НАБОРУ профилей: владельцы + активные друзья.

        Друзья входят потому, что устройство у них от этих профилей: объявление
        вида «профиль ставится на паузу» касается их напрямую, а узнать иначе им
        неоткуда — владелец пересказывать не обязан. Админ выбирает профили, а
        не людей, поэтому про друзей его предупреждают на экране выбора.

        DISTINCT-инвариант: один человек
        может оказаться и владельцем, и другом чужого устройства, а доставка
        обязана быть одна.
        """
        ids_list = sorted({int(c) for c in (client_ids or ())})
        if not ids_list:
            return []
        rows = self._users.recipients(ids_list, owners_only)
        ids = {int(r["tg_id"]) for r in rows}
        ids.discard(int(exclude_tg_id))
        return sorted(ids)
