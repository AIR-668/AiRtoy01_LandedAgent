#!/usr/bin/env python3
"""PreToolUse hook for Bash: keep the development terminal free of alert-prone patterns.

It blocks (exit 2, reason on stderr, which Claude Code shows to the model):

* heredocs (write files with the Write / Edit tools instead);
* running a script from a temp directory (``/tmp``, ``$TMPDIR``, ...);
* loopback, link-local, private, metadata and internal-network addresses or host names;
* dangerous URL schemes (script, file and data URLs).

See CLAUDE.md, "安全红线" and its appendix "SOC-safe 开发习惯". The patterns live in
``soc_rules.json`` next to this file, stored as segments that are joined at load time, so neither
file spells a blocked string out in full. IP literals are judged with :mod:`ipaddress`, so no
address list is needed; the RFC 5737 / RFC 3849 documentation ranges are allowed.

Runs on the system ``python3`` (3.9+), standard library only. It is registered next to
``.claude/hooks/guard.py``, which keeps its own rules (force push, secrets, protected branches).
"""

from __future__ import annotations

import ipaddress
import json
import os
import re
import shlex
import sys
from typing import Any, Dict, Iterator, List, Optional, Union

HOOK_NAME = "scripts/hooks/soc_guard.py"
RULES_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "soc_rules.json")

IPAddress = Union[ipaddress.IPv4Address, ipaddress.IPv6Address]

HEREDOC_FIX = "Write files with the Write / Edit tools instead of a heredoc."
TEMP_FIX = (
    "Do not run scripts from a temp directory. Write a one-off script with the Write tool to "
    ".claude/scratch/ (git-ignored) and delete it afterwards."
)
ADDRESS_FIX = (
    "Development commands never name or contact loopback, metadata or internal-network hosts. "
    "Use example.com or the documentation ranges (RFC 5737 / RFC 3849) in examples, and leave "
    "local services to the user."
)
SCHEME_FIX = "Script, file and data URLs are not allowed on the command line."

_ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_SEGMENT_SPLIT = re.compile(r"\|\||&&|[;|&\n]|\$\(|`|[()]")
_URL_HOST = re.compile(
    r"(?i)(?<![\w.+-])[a-z][a-z0-9+.\-]*://(?:[^\s/@'\"<>]*@)?(\[[^\]\s]*\]|[^\s/:?#'\"<>\\]+)"
)
_DOTTED_V4 = re.compile(r"(?<![\w.])(?:\d{1,3}\.){3}\d{1,3}(?![\w.])")
_V6_CANDIDATE = re.compile(
    r"(?<![\w:.])\[?([0-9A-Fa-f]{0,4}(?::[0-9A-Fa-f]{0,4}){2,7}(?:\.\d{1,3}){0,3})\]?(?![\w:\-])"
)
_LOOSE_V4 = re.compile(r"(?i)^[0-9a-fx.]+$")


def _join(parts: List[str]) -> str:
    return "".join(parts)


def load_rules(path: str = RULES_FILE) -> Dict[str, Any]:
    """Read ``soc_rules.json`` and join every segmented pattern."""
    with open(path, encoding="utf-8") as handle:
        raw = json.load(handle)
    return {
        "heredoc": _join(raw["heredoc_operator"]),
        "temp_dirs": tuple(_join(p) for p in raw["temp_dirs"]),
        "temp_dir_names": {_join(p) for p in raw["temp_dir_names"]},
        "interpreters": set(raw["interpreters"]),
        "launchers": set(raw["launchers"]),
        "loopback_names": {_join(p).lower() for p in raw["loopback_names"]},
        "metadata_names": {_join(p).lower() for p in raw["metadata_names"]},
        "internal_suffixes": tuple(_join(p).lower() for p in raw["internal_suffixes"]),
        "schemes": [_join(p).lower() for p in raw["dangerous_schemes"]],
        "data_scheme": _join(raw["data_scheme"]).lower(),
        "doc_networks": [ipaddress.ip_network(_join(p)) for p in raw["documentation_networks"]],
    }


# ── heredocs ────────────────────────────────────────────────────────────────────────────────


def find_heredoc(command: str, rules: Dict[str, Any]) -> Optional[str]:
    """Return the delimiter of a complete heredoc in ``command`` (``<<<`` strings are fine)."""
    operator = re.escape(rules["heredoc"])
    pattern = re.compile(r"(?<![<\d])" + operator + r"(?!<)-?[ \t]*(['\"]?)([A-Za-z_][\w.\-]*)\1")
    for match in pattern.finditer(command):
        delimiter = match.group(2)
        later_lines = command[match.end() :].split("\n")[1:]
        if any(line.strip() == delimiter for line in later_lines):
            return delimiter
    return None


# ── scripts in temp directories ─────────────────────────────────────────────────────────────


def _words(segment: str) -> List[str]:
    try:
        return shlex.split(segment, posix=True)
    except ValueError:
        return segment.split()


def _is_temp_path(word: str, rules: Dict[str, Any]) -> bool:
    for candidate in [word, *word.split("=")[1:]]:
        item = candidate.strip("'\"")
        if item.rstrip("/") in rules["temp_dir_names"] or item.startswith(rules["temp_dirs"]):
            return True
    return False


def _is_interpreter(word: str, rules: Dict[str, Any]) -> bool:
    base = os.path.basename(word) if word != "." else word
    if base in rules["interpreters"]:
        return True
    return re.fullmatch(r"python\d+(\.\d+)?w?", base) is not None


def _program_index(words: List[str], rules: Dict[str, Any]) -> Optional[int]:
    """Index of the program a segment runs, skipping ``VAR=x``, launchers and their options."""
    index = 0
    while index < len(words):
        word = words[index]
        if _ASSIGNMENT.match(word):
            index += 1
            continue
        if os.path.basename(word) in rules["launchers"]:
            index += 1
            while index < len(words) and (
                words[index].startswith("-") or words[index] in {"run", "tool", "exec"}
            ):
                index += 1
            continue
        return index
    return None


def find_temp_script(command: str, cwd: str, rules: Dict[str, Any]) -> bool:
    """True when the command runs a script that lives in (or is run from) a temp directory."""
    in_temp = bool(cwd) and _is_temp_path(cwd.rstrip("/") + "/", rules)
    for segment in _SEGMENT_SPLIT.split(command):
        words = _words(segment)
        start = _program_index(words, rules)
        if start is None:
            continue
        program, args = words[start], words[start + 1 :]
        if program == "cd":
            target = next((a for a in args if not a.startswith("-")), "")
            in_temp = _is_temp_path(target, rules) if target else False
            continue
        if _is_temp_path(program, rules):
            return True
        if in_temp and program.startswith("./"):
            return True
        if _is_interpreter(program, rules):
            if any(_is_temp_path(arg, rules) for arg in args):
                return True
            if in_temp and any(arg != "--version" for arg in args):
                return True
    return False


# ── addresses and host names ────────────────────────────────────────────────────────────────


def _loose_ipv4(text: str) -> Optional[ipaddress.IPv4Address]:
    """Parse the 1-4 part decimal / octal / hex forms browsers accept for an IPv4 host."""
    if not _LOOSE_V4.match(text) or not any(ch.isdigit() for ch in text):
        return None
    parts = text.split(".")
    if not 1 <= len(parts) <= 4 or "" in parts:
        return None
    numbers: List[int] = []
    for part in parts:
        lowered = part.lower()
        try:
            if lowered.startswith("0x"):
                numbers.append(int(lowered[2:] or "0", 16))
            elif len(lowered) > 1 and lowered.startswith("0"):
                numbers.append(int(lowered, 8))
            else:
                numbers.append(int(lowered, 10))
        except ValueError:
            return None
    head, last = numbers[:-1], numbers[-1]
    if any(n > 255 for n in head) or last >= 256 ** (5 - len(numbers)):
        return None
    value = 0
    for n in head:
        value = value * 256 + n
    value = value * 256 ** (5 - len(numbers)) + last
    return ipaddress.IPv4Address(value)


def _address_problem(address: IPAddress, rules: Dict[str, Any]) -> Optional[str]:
    if any(address in net for net in rules["doc_networks"] if net.version == address.version):
        return None
    if isinstance(address, ipaddress.IPv6Address):
        mapped = address.ipv4_mapped or address.sixtofour
        if mapped is not None:
            return _address_problem(mapped, rules)
    checks = (
        (address.is_loopback, "a loopback address"),
        (address.is_link_local, "a link-local (metadata) address"),
        (address.is_unspecified, "an unspecified address"),
        (address.is_private or not address.is_global, "a private / internal-network address"),
    )
    return next((label for hit, label in checks if hit), None)


def _host_address(host: str) -> Optional[IPAddress]:
    try:
        return ipaddress.ip_address(host.split("%", maxsplit=1)[0])
    except ValueError:
        return _loose_ipv4(host)


def _host_problem(host: str, rules: Dict[str, Any]) -> Optional[str]:
    host = host.strip("[]").lower().rstrip(".")
    if not host:
        return None
    address = _host_address(host)
    if address is not None:
        return _address_problem(address, rules)
    loopback_suffixes = tuple("." + name for name in rules["loopback_names"])
    checks = (
        (
            host in rules["loopback_names"] or host.endswith(loopback_suffixes),
            "a loopback host name",
        ),
        (host in rules["metadata_names"], "a metadata host name"),
        (host.endswith(rules["internal_suffixes"]), "an internal-network host name"),
        ("." not in host, "a single-label (internal) host name"),
    )
    return next((label for hit, label in checks if hit), None)


def _iter_free_addresses(command: str) -> Iterator[IPAddress]:
    for match in _DOTTED_V4.finditer(command):
        try:
            yield ipaddress.IPv4Address(match.group(0))
        except ValueError:
            continue
    for match in _V6_CANDIDATE.finditer(command):
        text = match.group(1)
        if text.count(":") < 2 or text == "::":
            continue
        try:
            yield ipaddress.IPv6Address(text)
        except ValueError:
            continue


def find_address(command: str, rules: Dict[str, Any]) -> Optional[str]:
    """Describe the first loopback / metadata / internal address or host name, if any."""
    for match in _URL_HOST.finditer(command):
        problem = _host_problem(match.group(1), rules)
        if problem:
            return problem
    for address in _iter_free_addresses(command):
        problem = _address_problem(address, rules)
        if problem:
            return problem
    lowered = command.lower()
    word_names = set(rules["loopback_names"])
    word_names.update(name for name in rules["metadata_names"] if "." in name)
    for name in word_names:
        if re.search(r"(?<![\w\-])" + re.escape(name) + r"(?![\w\-])", lowered):
            return "a loopback or metadata host name"
    return None


# ── dangerous schemes ───────────────────────────────────────────────────────────────────────


def find_scheme(command: str, rules: Dict[str, Any]) -> bool:
    lowered = command.lower()
    for scheme in rules["schemes"]:
        if re.search(r"(?<![\w\-])" + re.escape(scheme), lowered):
            return True
    data = re.compile(
        r"(?<![\w\-])" + re.escape(rules["data_scheme"]) + r"\s*(?:[a-z]+/[a-z0-9.+\-]+)?[;,]"
    )
    return data.search(lowered) is not None


# ── entry point ─────────────────────────────────────────────────────────────────────────────


def check_command(command: str, cwd: str = "", rules: Optional[Dict[str, Any]] = None) -> str:
    """Return the reason to block ``command`` ("" when it may run)."""
    rules = rules or load_rules()
    delimiter = find_heredoc(command, rules)
    if delimiter:
        return "the command uses a heredoc (" + delimiter + "). " + HEREDOC_FIX
    if find_temp_script(command, cwd, rules):
        return "the command runs a script from a temp directory. " + TEMP_FIX
    if find_scheme(command, rules):
        return "the command contains a dangerous URL scheme. " + SCHEME_FIX
    problem = find_address(command, rules)
    if problem:
        return "the command names " + problem + ". " + ADDRESS_FIX
    return ""


def read_payload() -> Any:
    """The hook input: JSON that Claude Code sends as UTF-8.

    Read as bytes (``sys.stdin.buffer``), so json decodes UTF-8 itself: text-mode stdin would use
    the Windows console code page (cp1252, cp936 ...) and fail, or garble the command, as soon
    as it holds a non-ASCII character, and the check would be skipped. A plain text stream
    (tests) is read as it is.

    Raises:
        ValueError: not JSON, or not UTF-8 (``UnicodeDecodeError`` is a ``ValueError``).
    """
    return json.load(getattr(sys.stdin, "buffer", sys.stdin))


def write_reason(text: str) -> None:
    """Write the block reason to stderr as UTF-8 bytes, whatever the console code page.

    The reason can quote the command (a heredoc delimiter, a host name): on a Windows console
    code page a non-ASCII one would raise UnicodeEncodeError, and a crashed hook (exit 1) lets
    the command run. Claude Code reads hook output as UTF-8.
    """
    buffer = getattr(sys.stderr, "buffer", None)
    if buffer is None:  # a plain text stream (tests): no encoding step to fail
        sys.stderr.write(text)
        return
    sys.stderr.flush()
    buffer.write(text.encode("utf-8", "backslashreplace"))
    buffer.flush()


def main() -> int:
    try:
        payload = read_payload()
    except ValueError:
        return 0
    if not isinstance(payload, dict) or payload.get("tool_name") != "Bash":
        return 0
    tool_input = payload.get("tool_input")
    command = tool_input.get("command") if isinstance(tool_input, dict) else None
    if not isinstance(command, str) or not command.strip():
        return 0
    cwd = payload.get("cwd")
    reason = check_command(command, cwd if isinstance(cwd, str) else "")
    if reason:
        write_reason("Blocked by " + HOOK_NAME + ": " + reason + "\n")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
