"""common.py — помощники раздела профилей: профиль по номеру, таблица «профиля нет», ручные причины блокировки.

Профиль по номеру читается двумя способами, оба здесь: `profile` — отказ «профиля нет» наружу, его ловит обработчик
своей таблицей; `profile_of` — `None`, для вида реестра и развилки «нет — другой экран». Таблица «профиля нет» одна
на раздел (`GONE`): таблица модуля — только она и свои коды поверх, иначе один и тот же пропавший профиль на одном
экране говорит одно, на соседнем — другое.

Общее у разделов — в каркасе: отказ словами (`errors.why`, `errors.refused`), пачка чтений и все устройства профиля
(`reads.batch_ok` — «профиля нет» прежде прочих, `reads.devices_all`, `reads.PAGE`), диалоги ввода (`show.keep_input`,
`show.gone`, `show.back_to_context`), имя бота для ссылок (`links.bot_name`).
"""
from __future__ import annotations

from typing import Final, get_args

from awgbot.agent.blocks.model import ManualProfile
from awgbot.agent.users import api as users_api
from awgbot.agent.users.model import NO_PROFILE, Profile
from awgbot.bot import errors
from awgbot.bot.agent import Link
from awgbot.proto.errors import RemoteError
from awgbot.render.textfmt.atoms import Toast

GONE: Final = {NO_PROFILE: Toast.no_profile}       # профиля нет — нажатию всплывашка
MANUAL: Final[tuple[str, ...]] = get_args(ManualProfile)     # ручные причины блокировки профиля, по порядку договора


def refusal_line(e: BaseException) -> str:
    """Итог «⚠️ …» отказа записи после ввода (диалог уже закрыт): исход неизвестен — словами «нет ответа», прочее —
    словами входа; строка журнала — здесь, наверх отказ не поднимается: экран-контекст с итогом его и говорит."""
    kind = errors.unsure(e) or errors.kind_of(e)
    errors.note(e, kind)
    return errors.line(kind)


async def profile(link: Link, n: int) -> Profile:
    """Профиль по номеру; нет его — отказ `no_profile` наружу."""
    got: Profile = await link.of(users_api.Api, "users").get(n)
    return got


async def profile_of(link: Link, n: int) -> Profile | None:
    """Профиль по номеру; нет его — `None`."""
    try:
        return await profile(link, n)
    except RemoteError as e:
        if errors.why(e) == NO_PROFILE:
            return None
        raise


__all__ = ["GONE", "MANUAL", "profile", "profile_of", "refusal_line"]
