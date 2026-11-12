"""right.py — чей канал Telegram: решения без ввода-вывода.

Два источника. Ответ Telegram на прямой вопрос (`owner_of` — то, что отдаёт `check`).
И запомненное слово: каждое решение управления опросом (отказ 409 «вебхук стоит»,
getWebhookInfo перед стартом опроса, снятый вебхук) записано вместе с моментом, и
переезд читает его, а не спрашивает Telegram каждым тактом: такт — раз в 3 с, а
вопрос с такой частотой — и расход, и маячок. Здесь же пороги «бот на второй стороне
отвечает» и «не принимает сообщения» — одни на всех, кто по ответу Telegram решает.

Запомненное слово читается двумя способами, и у них разные вопросы:
`held` — у кого право отвечать сейчас (у второй стороны — любое «не я», чьё бы слово
это ни было: Telegram, слово второй стороны, своя отметка о передаче); `told` —
что сказал сам Telegram (своя отметка «передал» его словом не считается).
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final

from awgbot.agent.channels.telegram.model import HookInfo, Verdict

HOOK_PENDING_MAX: Final = 5        # очередь у адреса второй стороны не больше — Telegram ей доставляет
HOOK_ERR_S: Final = 10 * 60        # ошибка доставки свежее — бот на второй стороне не отвечает

# причины записи «у второй стороны», которые сказал Telegram: отказ 409 опроса и getWebhookInfo
TOLD_AWAY: Final = frozenset({"webhook", "webhook_info"})


@dataclass(frozen=True)
class After:
    """Слово в счёт, только если сказано после момента: `since` — строкой момента, `at_ts` —
    секундами с долями (есть у обоих — сравниваются они). `inclusive` — тот же момент в
    счёт."""
    since: str = ""
    at_ts: float | None = None
    inclusive: bool = False


def _num(value: object) -> float | None:
    if value is None or not isinstance(value, (int, float, str)):
        return None
    try:
        return float(value)
    except ValueError:
        return None


def _fresh(word: Mapping[str, object], after: After | None) -> bool:
    if after is None:
        return True
    ts = _num(word.get("at_ts"))
    if after.at_ts is not None and ts is not None:
        return ts > after.at_ts or (after.inclusive and ts == after.at_ts)
    since = str(word.get("since") or "")
    return since > after.since or (after.inclusive and since == after.since)


def held(word: Mapping[str, object], after: After | None = None) -> Verdict:
    """У кого право отвечать по запомненному слову: «не я» — `peer`, сказанное раньше
    `after` — `unknown`; своё право (`mine`, отметки нет, запись испорчена) от момента не
    зависит."""
    if str(word.get("state") or "") != "away":
        return Verdict(owner="mine")
    return Verdict(owner="peer") if _fresh(word, after) else Verdict(owner="unknown")


def told(word: Mapping[str, object], after: After | None = None) -> Verdict:
    """Что сказал Telegram по запомненному слову не раньше `after`: вебхук у второй стороны
    (409 или getWebhookInfo) — `peer`; вебхука нет — `mine` (опрос здесь возобновляется
    сам); своя отметка о передаче, слово раньше момента, отметки нет — `unknown`."""
    if not _fresh(word, after):
        return Verdict(owner="unknown")
    if str(word.get("why") or "") in TOLD_AWAY:          # причину «у второй стороны» пишут только вместе с ним
        return Verdict(owner="peer")
    if str(word.get("state") or "") == "mine":
        return Verdict(owner="mine")
    return Verdict(owner="unknown")


def owner_of(info: HookInfo | None) -> Verdict:
    """Ответ getWebhookInfo — вердиктом. Адрес приёма стоит — сообщения идут второй стороне
    (сервер свой адрес не ставит никогда); адреса нет — получатель этот сервер (его опрос
    сам возобновляется, когда адреса нет); не ответил — `unknown`."""
    if info is None:
        return Verdict(owner="unknown")
    return Verdict(owner="peer" if info.url else "mine", pending=info.pending, error=info.error,
                   error_at=info.error_at)


# ── пороги по ответу Telegram ───────────────────────────────────────────────

Seen = Verdict | Mapping[str, Any] | None         # словарь — ответ прежнего вида, как его отдаёт прежний слой


def _moment_ts(moment: str | None) -> float:
    if not moment:
        return 0.0
    try:
        return datetime.fromisoformat(moment).timestamp()
    except ValueError:
        return 0.0


def _hook(info: Seen) -> tuple[bool, int, float] | None:
    """(адрес стоит, очередь, момент ошибки доставки в секундах; 0 — ошибки нет). Ответ —
    вердиктом или словарём getWebhookInfo прежнего вида (`url`, `pending_update_count`,
    `last_error_date` секундами); не ответил или не разобрать — `None`."""
    if info is None:
        return None
    if isinstance(info, Verdict):
        if info.owner == "unknown":
            return None
        return info.owner == "peer", int(info.pending or 0), _moment_ts(info.error_at)
    try:
        pending = int(info.get("pending_update_count") or 0)
        err = float(info.get("last_error_date") or 0)
    except (TypeError, ValueError):
        return None
    return bool(str(info.get("url") or "")), pending, err


def queue(info: Seen) -> int:
    """Очередь сообщений по ответу; не ответил — 0."""
    hook = _hook(info)
    return 0 if hook is None else hook[1]


def answers(info: Seen, now: float) -> bool:
    """Бот на второй стороне отвечает: адрес стоит, очередь не больше HOOK_PENDING_MAX и
    ошибки доставки за HOOK_ERR_S нет. Адреса нет, очередь растёт, ошибка свежая,
    Telegram не ответил — не отвечает."""
    hook = _hook(info)
    if hook is None or not hook[0]:
        return False
    if hook[2] and now - hook[2] < HOOK_ERR_S:
        return False
    return hook[1] <= HOOK_PENDING_MAX


def failing(info: Seen, now: float) -> bool:
    """Бот на второй стороне не принимает сообщения: адрес стоит, очередь непуста, ошибка
    доставки свежее HOOK_ERR_S. Без адреса — не этот случай: его ставит только вторая
    сторона, снятый — уже не у неё."""
    hook = _hook(info)
    if hook is None:
        return False
    url, pending, err = hook
    return url and pending > 0 and err > 0 and now - err < HOOK_ERR_S
