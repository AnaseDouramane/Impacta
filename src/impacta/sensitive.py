"""Files and lines likely to hold passwords, keys or tokens.

The map keeps the text of the project's files, and the optional model layer
sends the diff of some of them to a provider. A project folder also holds
files git should ignore and does not (a ``.env``, a private key): their text
goes in neither. The map keeps their hash alone, which is all it takes to
notice a change.
"""

from __future__ import annotations

import re
from fnmatch import fnmatchcase
from pathlib import PurePosixPath

# Matched against the lower-case file name.
_NAMES = (
    ".env",
    ".env.*",
    "*.env",
    ".envrc",
    "*.pem",
    "*.key",
    "*.p8",
    "*.p12",
    "*.pfx",
    "*.jks",
    "*.keystore",
    "*.kdbx",
    "*.ppk",
    "*.gpg",
    "*.asc",
    "*.tfstate",
    "*.tfstate.*",
    "*.tfvars",
    "id_rsa*",
    "id_dsa*",
    "id_ecdsa*",
    "id_ed25519*",
    ".netrc",
    "_netrc",
    ".npmrc",
    ".pypirc",
    ".pgpass",
    ".htpasswd",
    ".git-credentials",
    "kubeconfig*",
)
# A word of the name that says what the file holds: creds.yaml, client_secret.json.
_WORDS = re.compile(
    r"(?:^|[^a-z])(?:secrets?|creds?|credentials?|passwords?|passwd|private[-_]?keys?"
    r"|service[-_]?account|tokens?|api[-_]?keys?)(?:[^a-z]|$)"
)
# Files whose text selection compares line by line, whatever they are called
# (secrets.py is a module), and those written to be shared.
_CODE = (".py", ".pyi", ".pyx", ".md", ".rst", ".html", ".jinja", ".jinja2", ".j2", ".sql")
_SAMPLES = (".example", ".sample", ".template", ".dist", ".tmpl")

WITHHELD = "[withheld]"
_ASSIGNED = re.compile(
    r"""(?ix)
    ( (?<![\w.-]) [\w.-]*
      (?: passw(?:or)?d | passphrase | secret | token | credential | authorization
        | (?: api | access | private )[-_]?key | \bauth\b | \bpwd\b )
      [\w.-]*
      ["']? \s* (?: [:=] | => ) \s* )
    ( \S .* )
    """
)
_IN_URL = re.compile(r"(?i)((?<![a-z0-9+.-])[a-z][a-z0-9+.-]*://[^\s/:@]*:)[^\s/@]+(@)")
_KNOWN = re.compile(
    r"\b(?:sk-[\w-]{16,}|gh[pousr]_\w{20,}|github_pat_\w{20,}|glpat-[\w-]{16,}|xox[abprs]-[\w-]{10,}"
    r"|AKIA[0-9A-Z]{16}|AIza[\w-]{30,}|eyJ[\w-]{10,}\.[\w-]{10,}\.[\w-]+)"
)
_KEY_BEGINS = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY")
_KEY_ENDS = re.compile(r"-----END [A-Z ]*PRIVATE KEY")
_ENCODED = re.compile(r"[-+ ]?[A-Za-z0-9+/=]{60,}")  # a line from inside a key


def is_sensitive(path: str) -> bool:
    """Whether a file's name says it holds secrets."""
    name = PurePosixPath(path).name.lower()
    if name.endswith(_CODE) or name.endswith(_SAMPLES):
        return False
    return any(fnmatchcase(name, pattern) for pattern in _NAMES) or bool(_WORDS.search(name))


def without_secrets(text: str) -> str:
    """``text`` with the values that look like secrets replaced, line by line."""
    lines = []
    in_key = False
    for line in text.splitlines():
        if in_key or _KEY_BEGINS.search(line):
            in_key = not _KEY_ENDS.search(line)
            lines.append(WITHHELD)
            continue
        if _ENCODED.fullmatch(line):
            lines.append(WITHHELD)
            continue
        line = _ASSIGNED.sub(rf"\g<1>{WITHHELD}", line)
        line = _IN_URL.sub(rf"\g<1>{WITHHELD}\g<2>", line)
        lines.append(_KNOWN.sub(WITHHELD, line))
    return "\n".join(lines)
