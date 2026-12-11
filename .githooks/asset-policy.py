#!/usr/bin/env python3
"""Staged-file asset policy, replacing the removed cargo xtask invocation.

Rule #1: original game material never belongs in this repository. See docs/asset-policy.md.
This is a port of xtask/src/policy.rs (now deleted with the stale Rust workspace).
"""

import json
import os
import re
import subprocess
import sys

MAX_FILE_SIZE = 512 * 1024
MAX_ENCODED_RUN = 512
ALLOWED_EXTENSIONS = {
    "rs", "toml", "tsv", "md", "txt", "lock", "yml", "yaml", "json", "conf", "hlsl",
    "hlsli", "ps1", "cmd", "sh", "patch", "svg", "py", "bt",
    "html", "css", "js", "c", "cc", "cpp", "cxx", "h", "hpp",
}
ALLOWED_NAMES = {
    ".gitignore", ".gitattributes", ".editorconfig",
    ".shellcheckrc", "pre-commit", "post-commit", "LICENSE", "LICENSE-MIT", "LICENSE-APACHE",
}
# User-supplied artwork for the GitHub/README banner: a real JPEG, not game
# material. Named so no other binary file is exempted by extension.
EXCEPTIONS = {
    "crates/pluto-formats/src/bcpack-tables.bin",
    "github-banner.jpg",
    "pluto-launcher.png",
    # The Series S profile's backdrop: our own generated artwork, like the
    # banner, not title material.
    "pluto-series-s.png",
}

# the project rules, the three rules that are mechanically checkable here.
CLEAN_ROOM_PREFIXES = (
    "crates/charon_rt/",
    "crates/charon_pe/",
    "crates/charon_pe_host/",
    "crates/charon_telemetry/",
)
CLEAN_ROOM_PATTERNS = (
    (re.compile(rb"\buse\s+pluto[_a-zA-Z0-9]*\b"), "imports the runtime crate"),
    (re.compile(rb"\bpluto_[a-z0-9_]+::"), "calls into the runtime crate"),
)
# Outside shader compilers/translators (DXC, SPIRV-Cross) are allowed
# (owner, 2026-12-06): no pattern refuses them any more.
SHADER_PREFIX = "crates/pluto-shader/"
SHADER_GATE = "team/SHADER-GATE-APPROVED.json"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FORBIDDEN_MAGIC = [
    (b"MZ", "PE executable"),
    (b"DXBC", "shader container"),
    (b"DDS ", "DDS texture"),
    (b"RIFF", "RIFF (audio/video)"),
    (b"BC\xc0\xde", "LLVM bitcode"),
    (b"Microsoft C/C++ MSF", "PDB"),
    (b"!<arch>", "library archive"),
    (b"PK\x03\x04", "zip"),
    (b"7z\xbc\xaf", "7-zip"),
    (b"MSCF", "cabinet"),
    (b"\xd0\xcf\x11\xe0", "MSI/OLE"),
]


def encoded_run(data):
    def payload(b):
        return (65 <= b <= 90) or (97 <= b <= 122) or (48 <= b <= 57) or b in b"+/="

    longest = 0
    current = 0
    for b in data:
        if payload(b):
            current += 1
            longest = max(longest, current)
        else:
            current = 0
    return longest


def hex_literal_run(data):
    longest = 0
    run = 0
    i = 0
    while i < len(data):
        b = data[i]
        if b in (0x5C, 0x30) and i + 1 < len(data) and data[i + 1] in (0x78, 0x58):
            j = i + 2
            while j < len(data) and (
                chr(data[j]).lower() in "0123456789abcdef" or data[j] == 0x5F
            ):
                j += 1
            run += sum(
                1 for c in data[i + 2:j] if chr(c).lower() in "0123456789abcdef"
            )
            longest = max(longest, run)
            while j < len(data) and chr(data[j]).isalnum():
                j += 1
            i = j
        elif b in (0x2C, 0x5C) or chr(b).isspace():
            i += 1
        else:
            run = 0
            i += 1
    return longest


def check(path, content):
    problems = []
    name = path.rsplit("/", 1)[-1]
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if name not in ALLOWED_NAMES and ext not in ALLOWED_EXTENSIONS:
        problems.append("file type not on the allowlist")
    if len(content) > MAX_FILE_SIZE:
        problems.append(
            "%d bytes exceeds the %d-byte limit" % (len(content), MAX_FILE_SIZE)
        )
    for magic, what in FORBIDDEN_MAGIC:
        if content.startswith(magic):
            problems.append("looks like a %s" % what)
    if b"\0" in content:
        problems.append("binary content (NUL bytes)")
    else:
        run = encoded_run(content)
        if run > MAX_ENCODED_RUN:
            problems.append("%d-character hex/base64 run (embedded data?)" % run)
        else:
            digits = hex_literal_run(content)
            if digits > MAX_ENCODED_RUN:
                problems.append("%d hex digits in one run of literals" % digits)
    return problems


def staged_files():
    out = subprocess.run(
        ["git", "diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z"],
        stdout=subprocess.PIPE,
        check=True,
    ).stdout
    return [p.decode("utf-8", "replace").replace("\\", "/") for p in out.split(b"\0") if p]


def shader_gate():
    """Files a human signed off, or None when no signed gate exists."""
    try:
        with open(os.path.join(ROOT, SHADER_GATE), encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return None
    files = {str(f).replace("\\", "/") for f in data.get("files") or []}
    # A standing approval names whole folders (owner decision, 2026-12-05).
    files |= {"prefix:" + str(p).replace("\\", "/") for p in data.get("prefixes") or []}
    return files


def gate_allows(signed, target):
    """Whether the signed gate names this file, or a folder that holds it."""
    if target in signed:
        return True
    return any(s.startswith("prefix:") and target.startswith(s[7:]) for s in signed)


def rule_violations(path, content, signed):
    """the project rules rules: clean room, shaders under the signed gate."""
    problems = []
    if path.endswith(".rs") and path.startswith(CLEAN_ROOM_PREFIXES):
        for pattern, what in CLEAN_ROOM_PATTERNS:
            if pattern.search(content):
                problems.append("clean room: %s" % what)
    touched = set()
    if path.startswith(SHADER_PREFIX):
        touched.add(path)
    if path.endswith(".patch"):
        for match in re.finditer(
            rb"\+\+\+ b/(crates/pluto-shader/[^\s]+)", content
        ):
            touched.add(match.group(1).decode("utf-8", "replace"))
    if touched:
        if signed is None:
            problems.append(
                "shaders: read-only; no signed %s" % SHADER_GATE
            )
        else:
            for target in sorted(touched):
                if not gate_allows(signed, target):
                    problems.append(
                        "shaders: %s is not named in %s" % (target, SHADER_GATE)
                    )
    return problems


def main():
    violations = []
    signed = shader_gate()
    files = staged_files()
    for path in files:
        if path in EXCEPTIONS:
            continue
        out = subprocess.run(
            ["git", "show", ":" + path], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
        )
        if out.returncode != 0:
            continue
        problems = check(path, out.stdout)
        problems += rule_violations(path, out.stdout, signed)
        for problem in problems:
            violations.append("%s: %s" % (path, problem))
    if violations:
        for v in violations:
            print("POLICY: " + v, file=sys.stderr)
        print(
            "%d asset-policy violation(s). Original game material may not be committed; "
            "see docs/asset-policy.md" % len(violations),
            file=sys.stderr,
        )
        return 1
    print("asset policy: %d files ok" % len(files))
    return 0


if __name__ == "__main__":
    sys.exit(main())
