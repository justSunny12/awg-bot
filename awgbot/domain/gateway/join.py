"""join.py — сопряжение на агенте шлюза: подключение командой из бота сервера AWG.

`awg-bot join <токен>` (tools/join.py) поднимает линк по токену и кладёт
файл сопряжения `/etc/awg-gw/join.json` (0600): id, слот, выпуск, срок,
порт канала, состояние pairing | accepted | linked | refused | done. Пока
сопряжение не доведено и токена бота нет, агент работает без Telegram
(runtime/main/join.py): только клиент канала и применение документа; сервер новой
формы доводит сопряжение первым применённым документом и без токена. Ход и
код — в `/run/awg-bot/join.status` (JSON), его читает терминал.

Тела — у модуля сопряжения агента шлюза (`agent/gw/join/`), порты —
`agentports_join.py`; здесь прежние имена методов и путей и то, что смотрит
на хост для портов модуля: имя хоста (сборщик эталонов подменяет `socket`
этого модуля) и строка env агента.
"""
from __future__ import annotations

import socket

from awgbot.domain.gateway.agentmods import gw

JOIN_FILE = "/etc/awg-gw/join.json"
STATUS_FILE = "/run/awg-bot/join.status"


def _hostname() -> str:
    return socket.gethostname()


class GatewayJoinMixin:
    """Сопряжение со стороны агента."""

    _join_file = JOIN_FILE
    _join_status_file = STATUS_FILE

    # ── файл сопряжения и файл хода ──────────────────────────────────────────

    def join_state(self) -> dict:
        return gw(self).join.state()

    def _join_save(self, data: dict) -> None:
        gw(self).join.save(data)

    def join_status(self, **fields) -> None:
        """Ход для терминала (`awg-bot join`, `--status`) — целиком, атомарно."""
        gw(self).join.status(**fields)

    def join_pairing(self) -> bool:
        """hello несёт join: код не введён, или код верный, а линк ещё на ключах токена."""
        return gw(self).join.pairing()

    def join_active(self) -> bool:
        """Агенту ещё нужен режим сопряжения (без Telegram): код не введён или
        после кода ещё не приехал токен бота шлюза."""
        return gw(self).join.active()

    # ── сессия сопряжения ────────────────────────────────────────────────────

    def join_hello(self) -> dict:
        """Поля hello сессии сопряжения; не сопряжение — пусто."""
        return gw(self).join.hello()

    def join_eph_in(self, msg: dict) -> str:
        """join_eph: код подтверждения на экран терминала. Возвращает код."""
        return gw(self).join.eph_in(msg)

    def join_next_open(self, msg: dict) -> dict:
        """link_next сессии сопряжения: конфиг новых ключей — под ключом
        сопряжения (box); не расшифровалось или ключа нет — без conf."""
        return gw(self).join.next_open(msg)

    def join_wrong_in(self, msg: dict) -> None:
        gw(self).join.wrong_in(msg)

    def join_refused_in(self, msg: dict) -> None:
        gw(self).join.refused_in(msg)

    def join_ok_in(self, msg: dict) -> bool:
        """join_ok: под ключом сопряжения — описатель администратора сервера: он —
        администратор шлюза, основная привязка — ADMIN_ID в env агента."""
        return gw(self).join.ok_in(msg)

    def _join_env_set(self, key: str, value: str | None) -> None:
        from awgbot.util import kvfile
        kvfile.set_line(self._cfg_env_path(), key, value)

    def join_linked(self) -> None:
        """Линк на постоянных ключах (смена ключей после кода закреплена):
        обвязка полным прогоном; агент полный — конец сопряжения сразу."""
        gw(self).join.linked()

    def join_doc_applied(self) -> bool:
        """Первый документ новой формы применён на постоянных ключах: True —
        сопряжение доведено, агенту нужен перезапуск полным (с ботом или без)."""
        return gw(self).join.doc_applied()

    def join_finish_start(self, bot_username: str = "") -> bool:
        """Полный старт агента после сопряжения (токен приехал): отметка первого
        старта — отсюда; файл сопряжения — прочь. True — это был конец сопряжения."""
        return gw(self).join.finish_start(bot_username)

    def join_done_pending(self) -> dict:
        """Тело join_done серверу ({"id"}) — агент полный, сопряжение доведено; иначе пусто."""
        return gw(self).join.done_pending()

    def join_done_sent(self) -> None:
        """Сервер принял join_done — файл сопряжения больше не нужен."""
        gw(self).join.done_sent()

    def join_fresh_uplink(self) -> bool:
        """Правило `fresh` первого аплинка: агент подключён командой (код подтверждён)."""
        return gw(self).join.fresh_uplink()
