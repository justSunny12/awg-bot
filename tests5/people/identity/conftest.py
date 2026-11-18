"""Стенд identity с готовыми людьми: всё состояние заводится только операциями договора.

`w.user(700)` — участник со своим профилем (принят код приглашения, `Profiled` о нём — «есть профиль»);
`w.appoint([tg(1)])` — назначенный администратор (`admin_put`, как у сопряжения шлюза: на сервере так же
назначил бы код); `w.claim(code, as_=…)` — предъявить код от имени аккаунта Telegram.
"""
from __future__ import annotations

from typing import Any

import pytest

from ._make import Ports, identity_stand, tg

PROFILE_BASE = 1000                                       # номера профилей теста — отдельно от номеров участников


class World:
    def __init__(self, tmp_path: Any, role: str = "server") -> None:
        self.ports = Ports()
        self.with_profile: set[int] = set()
        self.ports.profiled.answer_with(lambda participant: participant in self.with_profile)
        self.ports.profile.answer(None)
        self.ports.holder.answer(None)
        self.st, _ = identity_stand(tmp_path, ports=self.ports, role=role)
        self._target = PROFILE_BASE

    @property
    def api(self) -> Any:
        return self.st.api

    def claim(self, code: str, as_: str | int, label: str = "", handle: str = "") -> Any:
        self.st.act_as(as_ if isinstance(as_, str) else f"telegram:{as_}")
        try:
            return self.api.claim(code, label, handle)
        finally:
            self.st.act_as(None)

    def user(self, subject: int, label: str = "") -> int:
        """Участник с профилем по аккаунту `telegram:<subject>`; ответ — номер участника."""
        self._target += 1
        issued = self.api.code_issue("profile", self._target)
        got = self.claim(issued.code, subject, label)
        self.with_profile.add(got.participant)
        return int(got.participant)

    def appoint(self, bindings: list[Any] | None = None) -> int:
        return int(self.api.admin_put(bindings if bindings is not None else [tg(1)]).id)

    def admin_code(self, mode: str) -> str:
        self.st.act_as("cli:root")
        try:
            return str(self.api.admin_code(mode).code)
        finally:
            self.st.act_as(None)


@pytest.fixture
def w(tmp_path) -> World:
    return World(tmp_path)
