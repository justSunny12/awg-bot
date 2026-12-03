"""QR выдачи (`bot/qr.py`): блоб из ссылки `vpn://`, кадр серии AmneziaVPN, анимированный GIF, детерминизм; два
кадра по порядку восстанавливают блоб ссылки целиком.

Цена ошибки: приложение не склеивает серию или склеивает чужой конфиг — человек не подключится по QR.
"""
from __future__ import annotations

import base64
import struct

import pytest

from awgbot.bot import qr


def _make_vpn(raw: bytes) -> str:
    return "vpn://" + base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _frame(payload: str) -> tuple[int, int, int, bytes]:
    buf = base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4))
    magic, count, index, length = struct.unpack(">hBBI", buf[:8])
    assert len(buf) == 8 + length
    return magic, count, index, buf[8:]


def test_vpn_to_blob_roundtrips():
    raw = b"\x00\x01compressed-config\xff"
    assert qr._vpn_to_blob(_make_vpn(raw)) == raw


def test_chunk_frame_structure():
    magic, count, index, data = _frame(qr._chunk_frame(2, 1, b"abc"))
    assert (magic, count, index, data) == (qr.QR_MAGIC_CODE, 2, 1, b"abc")


def test_vpn_link_to_qr_gif_is_animated_gif():
    gif = qr.vpn_link_to_qr_gif(_make_vpn(b"x" * 200))
    assert isinstance(gif, bytes)
    assert gif[:6] in (b"GIF87a", b"GIF89a")


def test_qr_gif_deterministic_for_same_link():
    link = _make_vpn(b"same-payload-bytes")
    assert qr.vpn_link_to_qr_gif(link) == qr.vpn_link_to_qr_gif(link)


@pytest.mark.parametrize("size", [1, 199, 200])
def test_the_two_frames_in_order_give_back_the_blob_of_the_link(monkeypatch, size):
    raw = bytes(range(size))
    framed: list[str] = []
    real = qr._qr_image

    def image(payload: str):
        framed.append(payload)
        return real(payload)
    monkeypatch.setattr(qr, "_qr_image", image)
    qr.vpn_link_to_qr_gif(_make_vpn(raw))
    frames = [_frame(p) for p in framed]
    assert [(m, c, i) for m, c, i, _ in frames] == [(qr.QR_MAGIC_CODE, qr.FRAMES, i) for i in range(qr.FRAMES)]
    assert b"".join(d for *_, d in frames) == raw
