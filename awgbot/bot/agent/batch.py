"""batch.py — пачка чтений: один обход агента на экран.

Экран, которому нужно несколько ресурсов (профиль, срок, трафик, устройства),
собирает их одной пачкой: агент исполняет пачку из одних чтений в одной
читающей транзакции, и экран не покажет устройство, которого уже нет в
списке. Действия в пачку не берутся: у действия свой ключ и своя транзакция,
а в пачке ключа нет — двойное нажатие исполнило бы его дважды.

Отказ одного чтения — его `ApiError` (у агента не исполнены и остальные,
если пачка не открылась вовсе). Ответы разбираются тем же кодеком, что у
заглушки: ответ не по сигнатуре договора — отказ агента, а не ответ.
"""
from __future__ import annotations

from typing import Any, Protocol, Sequence

from awgbot.bot.agent.refusal import tag
from awgbot.proto.client import Call
from awgbot.proto.errors import ApiError
from awgbot.proto.frame import MAX_BATCH
from awgbot.proto.transport.base import BatchCall


class Batcher(Protocol):
    @property
    def via(self) -> str: ...

    def call_batch(self, calls: Sequence[BatchCall], *, actor: str | None = None,
                   dl: int | None = None) -> list[Any]: ...


def run(caller: Batcher, calls: Sequence[Call], actor: str | None, partial: bool) -> list[Any]:
    """Пачка `calls` от имени `actor` (синхронно — зовётся в нити). Пустая пачка — пустой
    ответ без обхода."""
    if not calls:
        return []
    if len(calls) > MAX_BATCH:
        raise ValueError(f"в пачке не больше {MAX_BATCH} чтений, а не {len(calls)}")
    acts = [c.op for c in calls if c.kind != "read"]
    if acts:
        raise ValueError(f"действие в пачке чтений: {', '.join(acts)} — его зовут отдельно, под ключом")
    got = caller.call_batch([(c.op, c.params) for c in calls], actor=actor, dl=max(c.dl for c in calls))
    out: list[Any] = []
    for call, wire in zip(calls, got, strict=True):
        try:
            if isinstance(wire, ApiError):
                raise wire
            out.append(call.result(wire, caller.via))
        except ApiError as e:
            tag(e, call.op)                         # слова отказа — по операции этого чтения
            if not partial:
                raise
            out.append(e)
    return out
