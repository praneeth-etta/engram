"""Remove secret values from text before it is written to disk.

Key names are kept; values are replaced with MASK. Errs toward over-redaction.
"""
import re

MASK = "[REDACTED]"

_SECRET_KEY = r"[\w.-]*(?:secret|passw(?:or)?d|pwd|token|api[_-]?key|access[_-]?key|private[_-]?key|credentials?)[\w.-]*"

# A secret value: not already masked, not an auth scheme word, not a URL (URL credentials have their own rule).
_VALUE = r"""(?!\[REDACTED\]|(?:Bearer|Basic)\s|https?://)([^\s"',;}]+)"""

_PATTERNS = [
    # PEM private key blocks
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)", re.S), MASK),
    # credentials inside URLs: scheme://user:pass@host
    (re.compile(r"(\b[a-z][a-z0-9+.-]*://[^\s:/@]+:)[^\s@/]+(@)", re.I), r"\1" + MASK + r"\2"),
    # well-known token formats
    (re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"), MASK),
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"), MASK),
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"), MASK),
    (re.compile(r"\bxox[abposr]-[A-Za-z0-9-]{10,}\b"), MASK),
    (re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b"), MASK),
    (re.compile(r"\bAIza[0-9A-Za-z_-]{30,}\b"), MASK),
    (re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]+"), MASK),
    # Authorization headers
    (re.compile(r"(\b(?:Bearer|Basic)\s+)[A-Za-z0-9._~+/=-]{8,}", re.I), r"\1" + MASK),
    # key = value anywhere; key: value only in config shapes (line start, or a quoted key),
    # so prose such as "the id_token: carries claims" is left alone.
    (re.compile(r"(\b" + _SECRET_KEY + r"""["']?\s*=\s*["']?)""" + _VALUE, re.I), r"\1" + MASK),
    (re.compile(r"""(^[ \t]*(?:-[ \t]+)?["']?""" + _SECRET_KEY + r"""["']?[ \t]*:[ \t]*["']?)""" + _VALUE, re.I | re.M), r"\1" + MASK),
    (re.compile(r"""(["']""" + _SECRET_KEY + r"""["'][ \t]*:[ \t]*["']?)""" + _VALUE, re.I), r"\1" + MASK),
]


def redact(text: str) -> str:
    for pattern, repl in _PATTERNS:
        text = pattern.sub(repl, text)
    return text
