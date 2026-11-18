"""Конверт GL1 (`agent/wire/envelope.py`): строка провода байт в байт как у 4.2.0, подпись нонсом получателя,
отказы кодом `Broken`, добивка, части длинного поля.

Цена ошибки: другая строка провода — шлюз и сервер (и переходный пакет, говорящий со шлюзом 4.2.x) не
понимают друг друга вовсе; подпись, принявшая изменённый байт, чужой ключ или чужой нонс, — слово чужой сессии
или подделка исполняются; пропущенный повтор `seq` — повтор старого слова исполняется второй раз; добивка вне
подписи — длину строки можно менять, не ломая подписи.
"""
from __future__ import annotations

import base64
import json

import pytest

from awgbot.agent.wire import envelope as env
from tests5.wire import _vectors as V

KEY = bytes.fromhex(V.CHANNEL_KEY)


def _payload(line: str) -> dict:
    """Тело строки провода как есть (для проверки формы, не разбором договора)."""
    body = line.strip()[len(env.PREFIX):].rsplit(".", 1)[0]
    return json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))


# ── эталон 4.2.0 ─────────────────────────────────────────────────────────────

def test_channel_key_is_the_42_key_of_the_same_link():
    """Ключ канала из закрытого ключа линка — тот же, что у 4.2.0: иначе ни одно слово не сходится подписью."""
    assert env.channel_key(V.LINK_PRIV).hex() == V.CHANNEL_KEY, "ключ канала разошёлся с util/gwlink.channel_key 4.2.0"


def test_channel_key_of_a_malformed_link_key_is_a_value_error():
    with pytest.raises(ValueError):
        env.channel_key("not-base64!")
    with pytest.raises(ValueError):
        env.channel_key(base64.b64encode(b"\x01" * 31).decode())


def test_first_word_line_is_byte_for_byte_the_42_line():
    """Первое слово стороны — без нонса, `ts` из `now`, тело — ключи в порядке сборки и `t`, `seq`, `ts`."""
    got = env.pack(KEY, "hello", V.HELLO_BODY, seq=0, now=V.NOW)
    assert got == V.PACK_HELLO.encode(), "строка первого слова разошлась с util/gwlink.pack 4.2.0"


def test_padded_line_with_unicode_is_byte_for_byte_the_42_line():
    """Добивка до 512 полем «_» внутри подписи; кириллица — UTF-8 без экранирования, как в 4.2.0."""
    got = env.pack(KEY, "snap", V.PAD_BODY, seq=3, pad=env.PAD_SNAP, now=V.NOW, nonce=V.SRV_NONCE)
    assert got == V.PACK_PAD.encode(), "строка снимка с добивкой разошлась с 4.2.0"


def test_delta_line_with_null_and_fractional_time_is_byte_for_byte_the_42_line():
    got = env.pack(KEY, "delta", V.DELTA_BODY, seq=4, pad=env.PAD_DELTA, now=V.NOW + 1.5, nonce=V.SRV_NONCE)
    assert got == V.PACK_DELTA.encode(), "строка дельты разошлась с 4.2.0 (null, список, ts целым)"


def test_42_lines_unpack_to_their_bodies():
    hello = env.unpack(KEY, V.PACK_HELLO)
    assert {k: hello[k] for k in V.HELLO_BODY} == V.HELLO_BODY
    assert (hello["t"], hello["seq"], hello["ts"]) == ("hello", 0, V.NOW)
    snap = env.unpack(KEY, V.PACK_PAD.encode(), nonce=V.SRV_NONCE)
    assert "_" not in snap, "добивка осталась в разобранном теле"
    assert {k: snap[k] for k in V.PAD_BODY} == V.PAD_BODY and snap["t"] == "snap" and snap["seq"] == 3
    delta = env.unpack(KEY, V.PACK_DELTA, nonce=V.SRV_NONCE, last_seq=3)
    assert delta["x"] is None and delta["l"] == [1, "a"] and delta["ts"] == V.NOW + 1


def test_nonce_field_form_is_the_42_form():
    assert env.nonce_b64(V.GW_NONCE) == V.NONCE_B64
    assert env.nonce_from(V.NONCE_B64) == V.GW_NONCE


def test_constants_of_the_envelope_are_the_42_constants():
    """Константы конверта — те, что в эталоне `kinds.json` 4.2.0, блок `envelope`."""
    assert (env.PREFIX, env.PROTO, env.NONCE_BYTES, env.MAX_LINE, env.PAD_SNAP, env.PAD_DELTA, env.CHUNK,
            env.MAX_CHUNKS) == ("GL1:", 2, 16, 262144, 512, 256, 131072, 64)
    assert env.MAC_BYTES == 20


# ── круговой проход ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("pad", [0, 256, 512])
def test_pack_then_unpack_returns_the_body_with_kind_seq_and_time(pad):
    body = {"a": 1, "b": "x", "c": [True, None], "d": {"e": "ё"}}
    line = env.pack(KEY, "cfg", body, seq=9, pad=pad, now=V.NOW, nonce=V.GW_NONCE)
    assert line.endswith(b"\n") and line.count(b"\n") == 1, "слово — одна строка с переводом строки"
    if pad:
        assert len(line) % pad == 0, f"длина строки с переводом строки не кратна {pad} (как эталон 4.2.0)"
    got = env.unpack(KEY, line, nonce=V.GW_NONCE, last_seq=8)
    assert {k: got[k] for k in body} == body
    assert (got["t"], got["seq"], got["ts"]) == ("cfg", 9, V.NOW)
    assert "_" not in got


def test_padding_is_inside_the_signature():
    """Добивку нельзя срезать, не сломав подписи: она — поле подписанного тела."""
    line = env.pack(KEY, "snap", {"x": 1}, seq=1, pad=512, now=V.NOW, nonce=V.GW_NONCE).decode()
    payload = _payload(line)
    assert set(payload["_"]) == {" "}, "добивка — не пробелы"
    payload.pop("_")
    forged = base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":")).encode()).decode().rstrip("=")
    line2 = env.PREFIX + forged + "." + line.strip().rsplit(".", 1)[1]
    with pytest.raises(env.EnvelopeError) as e:
        env.unpack(KEY, line2, nonce=V.GW_NONCE)
    assert e.value.code == "signature"


# ── отказы ───────────────────────────────────────────────────────────────────

def _flip(line: str, at: int) -> str:
    ch = line[at]
    return line[:at] + ("B" if ch != "B" else "C") + line[at + 1:]


def test_a_changed_byte_of_the_body_is_a_signature_refusal():
    line = V.PACK_HELLO
    with pytest.raises(env.EnvelopeError) as e:
        env.unpack(KEY, _flip(line, len(env.PREFIX) + 10))
    assert e.value.code == "signature", e.value.code


def test_a_changed_byte_of_the_mac_is_a_signature_refusal():
    line = V.PACK_HELLO.rstrip("\n")
    with pytest.raises(env.EnvelopeError) as e:
        env.unpack(KEY, _flip(line, len(line) - 3))
    assert e.value.code == "signature"


def test_another_key_is_a_signature_refusal():
    other = env.channel_key(base64.b64encode(b"DUMMY-OTHER-LINK-PRIVATE-KEY-32!").decode())
    with pytest.raises(env.EnvelopeError) as e:
        env.unpack(other, V.PACK_HELLO)
    assert e.value.code == "signature"


def test_a_word_signed_for_another_session_nonce_is_refused():
    """Слово чужой сессии (подписано нонсом другого получателя) не принимается."""
    with pytest.raises(env.EnvelopeError) as e:
        env.unpack(KEY, V.PACK_PAD, nonce=V.GW_NONCE)
    assert e.value.code == "signature"


def test_a_first_word_is_not_accepted_where_a_nonce_signed_word_is_expected():
    """`hello` подписан без нонса; там, где ждут слово под своим нонсом, он не проходит."""
    with pytest.raises(env.EnvelopeError) as e:
        env.unpack(KEY, V.PACK_HELLO, nonce=V.SRV_NONCE)
    assert e.value.code == "signature"


@pytest.mark.parametrize("last", [3, 4, 100])
def test_a_repeated_or_older_seq_is_a_replay(last):
    with pytest.raises(env.EnvelopeError) as e:
        env.unpack(KEY, V.PACK_PAD, nonce=V.SRV_NONCE, last_seq=last)
    assert e.value.code == "replay", "повтор старого слова принят"


def test_a_truncated_line_is_refused():
    line = V.PACK_HELLO.rstrip("\n")
    for cut in (len(line) - 1, len(line) // 2, len(env.PREFIX) + 1):
        with pytest.raises(env.EnvelopeError) as e:
            env.unpack(KEY, line[:cut])
        assert e.value.code in ("damaged", "signature", "not_message"), (cut, e.value.code)


@pytest.mark.parametrize("line,code", [("", "not_message"), ("hello", "not_message"), ("GL2:abc.def", "not_message"),
                                       ("GL1:", "not_message"), ("GL1:abc", "not_message"), ("GL1:!!!.###", "damaged"),
                                       ("GL1:abcde.AAAA", "damaged")])
def test_garbage_is_not_a_message(line, code):
    """Без префикса и точки — не слово; знаки вне base64url или длина, которой у base64 не бывает, — порча, а не
    подпись."""
    with pytest.raises(env.EnvelopeError) as e:
        env.unpack(KEY, line)
    assert e.value.code == code, e.value.code


def test_a_line_longer_than_the_limit_is_too_long():
    line = "GL1:" + "A" * env.MAX_LINE + ".AAAA"
    with pytest.raises(env.EnvelopeError) as e:
        env.unpack(KEY, line)
    assert e.value.code == "too_long"


def test_a_signed_body_without_kind_is_no_kind():
    """Подпись сошлась, а вида `t` нет — отказ кодом `no_kind`, а не тело без вида."""
    import hashlib
    import hmac
    payload = json.dumps({"seq": 1, "ts": V.NOW}, separators=(",", ":")).encode()
    mac = hmac.new(KEY, payload, hashlib.sha256).digest()[:env.MAC_BYTES]
    line = env.PREFIX + env.b64u(payload) + "." + env.b64u(mac)
    with pytest.raises(env.EnvelopeError) as e:
        env.unpack(KEY, line)
    assert e.value.code == "no_kind"


def test_envelope_error_is_a_value_error_with_a_code_and_no_human_text():
    e = env.EnvelopeError("replay")
    assert isinstance(e, ValueError) and e.code == "replay" and str(e) == "replay"


# ── мелочи формы ─────────────────────────────────────────────────────────────

def test_new_nonce_is_random_of_the_declared_length():
    a, b = env.new_nonce(), env.new_nonce()
    assert len(a) == env.NONCE_BYTES and a != b


@pytest.mark.parametrize("bad", [None, 5, "", "AAEC", "!!!!", "A" * 40])
def test_a_nonce_not_of_the_form_is_damaged(bad):
    with pytest.raises(env.EnvelopeError) as e:
        env.nonce_from(bad)
    assert e.value.code == "damaged"


@pytest.mark.parametrize("data", [b"", b"\x00", b"\xff" * 7, bytes(range(256))])
def test_b64u_round_trip_without_padding(data):
    text = env.b64u(data)
    assert "=" not in text and "+" not in text and "/" not in text
    assert env.unb64u(text) == data


@pytest.mark.parametrize("bad", ["@@@", "ab+c", "ab/c", "ab=c", "abcde", "ab c"])
def test_unb64u_refuses_garbage(bad):
    with pytest.raises(ValueError):
        env.unb64u(bad)


def test_pack_takes_the_time_from_the_caller():
    """Часов конверт не читает: `ts` — `now` отправителя целым, `now` обязателен."""
    import inspect
    assert inspect.signature(env.pack).parameters["now"].default is inspect.Parameter.empty
    line = env.pack(KEY, "cfg", {}, seq=1, now=12345.9)
    assert env.unpack(KEY, line)["ts"] == 12345


def test_split_cuts_into_parts_of_at_most_size_and_joins_back():
    blob = "x" * (env.CHUNK * 2 + 5)
    parts = env.split(blob)
    assert "".join(parts) == blob and len(parts) == 3 and all(len(p) <= env.CHUNK for p in parts)
    assert env.split("abc", 2) == ["ab", "c"]


def test_split_refuses_more_than_max_chunks():
    with pytest.raises(ValueError):
        env.split("x" * (env.MAX_CHUNKS + 1), 1)
    assert len(env.split("x" * env.MAX_CHUNKS, 1)) == env.MAX_CHUNKS


def test_tcp_keepalive_answers_a_flag_instead_of_breaking_the_session():
    """Не вышло включить keepalive (не Linux) — `False`, сессия работает и так; исключением это не кончается."""
    import socket
    import sys
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        got = env.tcp_keepalive(s, idle=60, interval=10, count=3)
    finally:
        s.close()
    assert isinstance(got, bool)
    if sys.platform.startswith("linux"):
        assert got is True, "на Linux keepalive сокета не включился"
