"""token.py — аварийная смена токена бота шлюза на ВПС: кому можно, проверка «бот не сервера и не другого шлюза», запись; на шлюз токен уезжает разделом token документа.

Тело — у модуля слотов агента (`agent/slots/token/ops.py`); здесь прежние имена.
"""
from __future__ import annotations


class TokenMixin:
    """Токен бота шлюза меняют только аварийно; смена живёт на сервере, на шлюз
    токен везёт канал конфигурации (подробно — у модуля слотов агента)."""

    _TOKEN_PUSH_KEY = "gw_token_push"     # отпечаток токена, введённого кнопкой: только такой едет шлюзу

    def gateway_token_replace(self, slot_id: int, token: str) -> None:
        """Новый токен слота — в env ВПС и метка «введён кнопкой»: раздел token
        документа едет только с ним."""
        self.agent.token.replace(slot_id, token)

    def gateway_token_pushed(self, slot_id: int, token: str) -> bool:
        return self.agent.token.pushed(slot_id, token)

    def gateway_token_slots(self) -> list[tuple[int, str]]:
        """Шлюзы, которым токен можно довезти каналом: [(слот, «имя (подпись)»)]."""
        return self.agent.token.slots()

    def gateway_token_check(self, slot_id: int, token: str, bot_id: int, username: str) -> dict:
        """Новый токен годится этому слоту: бот не сервера AWG и не занят другим
        шлюзом. Нет — ServiceError с причиной словами. {"new_bot", "username"}."""
        return self.agent.token.check(slot_id, token, bot_id, username)

    def gateway_bot_is_off(self, slot_id: int) -> bool:
        """Администратор решил: шлюз слота — без бота."""
        return self.agent.token.off(slot_id)

    def gateway_no_bot(self, slot_id: int) -> bool:
        """У шлюза слота своего бота нет (решение администратора или снимок новой формы без
        бота): уведомления сервера о таком шлюзе ведут к командам на нём, а не в чат его бота."""
        from awgbot.common.gwchan import gwsnapshot
        return gwsnapshot.without_bot(self.gateway_bot_is_off(slot_id), self.gwlink_agent_caps(slot_id),
                                      self.gwlink_snapshot(slot_id))

    def gateway_bot_off(self, slot_id: int) -> None:
        """Убрать бота шлюза: токен — прочь с сервера, решение — шлюзу разделом документа."""
        self.agent.token.turn_off(slot_id)
