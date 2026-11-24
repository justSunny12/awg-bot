from __future__ import annotations

import pytest

from ._make import Rig, make


@pytest.fixture
def inviter(tmp_path) -> Rig:
    """Сервер, который приглашает (вторая сторона — стенд на проводе, `TestAcceptor`)."""
    return make(tmp_path, role="inviter", name="inv")


@pytest.fixture
def acceptor(tmp_path) -> Rig:
    """Сервер, который принимает приглашение (вторая сторона — стенд на проводе, `TestInviter`)."""
    return make(tmp_path, role="acceptor", name="acc")
