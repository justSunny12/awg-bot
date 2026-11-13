"""linki1.py — I1 линка: тот же I1, что у
устройств пользователей, — строка `#I1` интерфейса AWG сервера как есть.

Бот этот I1 не создаёт и не меняет: его задают на хосте руками, генератор
конфигов берёт его и из закомментированной строки (`infra/awg/parsers.py`).
Линк берёт значение тем же разбором и только на шлюзовую сторону
(`LINK_I1` в `--rekey-stage`). Строки нет или она пустая — линк без I1.

Чтение I1 интерфейса — у модуля слотов агента (`agent/slots/rekey/_i1.py`);
здесь прежние имена и чтение файла шлюзовой стороны линка (у службы хоста) для
порта модуля.
"""
from __future__ import annotations

from awgbot.agent.slots.rekey._i1 import READ_FAIL_BACKOFF_S  # noqa: F401  — прежнее имя
from awgbot.infra import awg


class LinkI1Mixin:
    """Значение I1 для линков и то, что стоит у линка сейчас."""

    def gateway_client_i1(self, cached: bool = False) -> tuple[bool, str]:
        """(прочитано, значение) I1 интерфейса AWG сервера; пусто — строки нет
        или она пустая. Не прочитано (интерфейс не отвечает) — (False, "").
        cached (такт живости) — после неудачи чтения без exec какое-то время."""
        return self.agent.rekey.client_i1(cached)

    def _gw_link_conf_path(self, gw) -> str:
        return f"/root/gw-{gw.link_if}.conf"

    def gateway_link_i1(self, gw) -> tuple[bool, str]:
        """(прочитано, значение) I1 выданной шлюзовой стороны линка (у службы хоста).
        Не прочитана — `(False, "")`: «не узнать», а не «I1 нет»."""
        from awgbot.infra import hostfiles
        try:
            text = hostfiles.text(self._gw_link_conf_path(gw))
        except (OSError, hostfiles.HostFilesRefused):
            return False, ""
        return True, str(awg._extract_param(text, "I1") or "").strip()
