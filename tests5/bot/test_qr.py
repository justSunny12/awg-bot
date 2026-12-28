"""QR выдачи (`bot/qr.py`): блоб из ссылки `vpn://`, кадр серии AmneziaVPN, анимированный GIF, детерминизм; два
кадра по порядку восстанавливают блоб ссылки целиком; кадры готового GIF — пиксель в пиксель нарисованный QR; кадр
в памяти — байт на пиксель.

Цена ошибки: приложение не склеивает серию или склеивает чужой конфиг — человек не подключится по QR.
"""
from __future__ import annotations

import base64
import io
import struct

import pytest
import qrcode
from PIL import Image

from awgbot.bot import qr


def _make_vpn(raw: bytes) -> str:
    return "vpn://" + base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _frame(payload: str) -> tuple[int, int, int, bytes]:
    buf = base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4))
    magic, count, index, length = struct.unpack(">hBBI", buf[:8])
    assert len(buf) == 8 + length
    return magic, count, index, buf[8:]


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


def _drawn(payload: str) -> Image.Image:
    """Эталон кадра: QR той же строки, нарисованный библиотекой в RGB."""
    code = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_L, border=4, box_size=12)
    code.add_data(payload)
    code.make(fit=True)
    return code.make_image(fill_color="black", back_color="white").convert("RGB")


def _framed(raw: bytes) -> list[str]:
    half = (len(raw) + 1) // 2
    return [qr._chunk_frame(2, i, raw[i * half:(i + 1) * half]) for i in range(2)]


def _on_side(image: Image.Image, side: int) -> Image.Image:
    canvas = Image.new("RGB", (side, side), "white")
    off = (side - image.size[0]) // 2
    canvas.paste(image, (off, off))
    return canvas


# 143 байта — половины 72 и 71: первая уже не помещается в версию QR второй, и меньший кадр ложится на поле
@pytest.mark.parametrize("size, same_side", [(2, True), (143, False), (1000, True), (1400, True)])
def test_every_frame_of_the_gif_is_the_drawn_qr_pixel_for_pixel(size, same_side):
    raw = bytes((i * 89 + 7) % 256 for i in range(size))
    drawn = [_drawn(p) for p in _framed(raw)]
    side = max(im.size[0] for im in drawn)
    assert (drawn[0].size == drawn[1].size) is same_side, "размер подобран под этот случай"
    gif = Image.open(io.BytesIO(qr.vpn_link_to_qr_gif(_make_vpn(raw))))
    assert (gif.n_frames, gif.size, gif.info["loop"]) == (qr.FRAMES, (side, side), 0)
    for i, want in enumerate(drawn):
        gif.seek(i)
        assert gif.info["duration"] == qr.FRAME_DURATION_MS
        assert gif.convert("RGB").tobytes() == _on_side(want, side).tobytes(), i


@pytest.mark.parametrize("size", [143, 1000])
def test_the_frames_are_written_from_one_byte_a_pixel(monkeypatch, size):
    """RGB — три байта на пиксель и квантование при записи: десятки мегабайт на выдачу, и память назад не отдаётся."""
    bands: list[int] = []
    real = Image.Image.save

    def save(self, fp, format=None, **params):
        bands.extend(len(im.getbands()) for im in (self, *params["append_images"]))
        return real(self, fp, format, **params)
    monkeypatch.setattr(Image.Image, "save", save)
    qr.vpn_link_to_qr_gif(_make_vpn(bytes((i * 89 + 7) % 256 for i in range(size))))
    assert bands == [1] * qr.FRAMES
