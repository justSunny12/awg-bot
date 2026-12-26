"""Смена порта sshd в главном файле (`sshdtext.rewrite_port`): строк `Port` нет — `Port N` встаёт после строк
`Include` в начале файла, но никогда не внутрь блока `Match`, даже если `Include` есть и там.

Цена ошибки: `Port` внутри `Match` sshd не принимает — проверка конфига отказывает, смена порта откатывается, и
порт через бота не сменить, а причина человеку непонятна.
"""
from __future__ import annotations

import re

from awgbot.core.host.sshdtext import rewrite_port


def _lines(text: str) -> list[str]:
    return [ln for ln in text.splitlines() if ln.strip() and not ln.lstrip().startswith("#")]


def test_the_port_goes_before_a_match_block_that_has_its_own_include():
    text = ("Include /etc/ssh/sshd_config.d/*.conf\nPermitRootLogin no\n"
            "Match Group sftp\n    Include /etc/ssh/sftp.d/*.conf\n    ForceCommand internal-sftp\n")
    lines = _lines(rewrite_port(text, 2222, True))
    assert lines.count("Port 2222") == 1, lines
    at, match = lines.index("Port 2222"), next(i for i, ln in enumerate(lines) if re.match(r"^\s*Match\b", ln))
    assert lines[at - 1].startswith("Include /etc/ssh/sshd_config.d"), f"Port не после Include в начале: {lines}"
    assert at < match, f"Port встал внутрь блока Match: {lines}"
