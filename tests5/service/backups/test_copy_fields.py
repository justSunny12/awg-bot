"""Поля события снятой копии — образец, снятый на прежнем коде: шлюзы ссылками, причины снятия кодами
(`EventKind`), шлюзы причин — отдельными списками; частичная копия — своим событием.

Цена ошибки: письмо и экран о копии теряют, по какому событию она снята и какие шлюзы были вне связи.
"""
from __future__ import annotations

from types import SimpleNamespace

from awgbot.agent.backups import _copy
from awgbot.agent.backups.model import Caption, EventWhy, GatewayRef, Made, Offline

AT, SEEN, KEEP = "2026-01-15T10:00:00+03:00", "2026-01-14T09:00:00+03:00", "2026-02-14T09:00:00+03:00"
A, B = GatewayRef(1, "gw-a", "Lab"), GatewayRef(2, "gw-b", "")


class _Events:
    def __init__(self) -> None:
        self.got: list[tuple[str, str, dict[str, object]]] = []

    def emit(self, kind: str, variant: str, fields: dict[str, object]) -> None:
        self.got.append((kind, variant, fields))


def _made(partial: bool) -> Made:
    return Made(names=["awg-backup-2026-01-15.tar.gpg"], partial=partial, made_at=AT,
                caption=Caption(gateways=[A, B], offline=[Offline(B, SEEN, KEEP)],
                                why=[EventWhy("rekey", A), EventWhy("token", None)]))


SAMPLE = {"at": AT, "names": ["awg-backup-2026-01-15.tar.gpg"], "mailed": False,
          "gateways": [{"id": 1, "name": "gw-a"}, {"id": 2, "name": "gw-b"}], "labels": ["Lab", ""],
          "offline": [{"id": 2, "name": "gw-b"}], "offline_seen": [SEEN], "offline_keep": [KEEP],
          "why": ["rekey", "token"], "why_slots": [{"id": 1, "name": "gw-a"}], "why_labels": ["Lab"]}


def test_the_fields_of_a_copy_are_the_sample():
    assert _copy.fields(_made(False)) == SAMPLE


def test_a_whole_and_a_partial_copy_go_out_as_their_own_events():
    events = _Events()
    ctx = SimpleNamespace(events=events)
    _copy._emit(ctx, _made(False))
    _copy._emit(ctx, _made(True))
    assert events.got == [("evt_backup_done", "", SAMPLE), ("evt_backup_partial", "", SAMPLE)]
