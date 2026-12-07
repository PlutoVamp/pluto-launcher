#!/usr/bin/env python3
"""Pluto hardware profile resolver (stdlib only, no third-party packages, no network)."""

from __future__ import annotations

import argparse
import contextlib
import io
import json
from pathlib import Path
import sys
from typing import Any


SCHEMA = "pluto.profiles/1"
ALLOWED_ENV_KEYS = frozenset(
    {
        "PLUTO_TEXTURE_MAX",
        "PLUTO_VRAM_BUDGET_MB",
        "PLUTO_CARD_ROOM_FOR_TARGETS_MB",
        "PLUTO_WINDOWS_BAR_MB",
    }
)
MIN_RAM_GB = 32
LOW_RAM_WARNING = "32 GB of system RAM is the documented minimum"
DEFAULT_CONFIG_PATH = Path(__file__).resolve().parent / "profiles.json"


def validate_config(config: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(config, dict):
        raise ValueError("profiles config must be a JSON object")
    if config.get("schema") != SCHEMA:
        raise ValueError(f"unsupported schema: {config.get('schema')!r} (expected {SCHEMA!r})")
    profiles = config.get("profiles")
    if not isinstance(profiles, list) or not profiles:
        raise ValueError("profiles list must be a non-empty array")

    for idx, profile in enumerate(profiles):
        if not isinstance(profile, dict):
            raise ValueError(f"profile at index {idx} must be an object")
        for req in ("name", "label", "min_vram_mb", "env"):
            if req not in profile:
                raise ValueError(f"profile {profile.get('name', idx)!r} missing required field {req!r}")
        if not isinstance(profile["min_vram_mb"], (int, float)) or profile["min_vram_mb"] < 0:
            raise ValueError(f"profile {profile['name']!r} has invalid min_vram_mb")
        env = profile["env"]
        if not isinstance(env, dict):
            raise ValueError(f"profile {profile['name']!r} env must be an object")
        unknown_keys = sorted(set(env.keys()) - ALLOWED_ENV_KEYS)
        if unknown_keys:
            raise ValueError(
                f"profile {profile['name']!r} contains disallowed env key(s): {', '.join(unknown_keys)}"
            )
    return config


def load_config(path: Path = DEFAULT_CONFIG_PATH) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    return validate_config(data)


def detect_profile(
    config: dict[str, Any], vram_mb: int, ram_gb: int
) -> dict[str, Any]:
    if vram_mb <= 0 or ram_gb <= 0:
        raise ValueError("vram_mb and ram_gb must be greater than 0")
    validated = validate_config(config)
    eligible = [p for p in validated["profiles"] if vram_mb >= p["min_vram_mb"]]
    if not eligible:
        raise ValueError(f"no profile matches {vram_mb} MB of VRAM")

    # Highest min_vram_mb wins; strict '>' preserves first-listed on ties.
    chosen = eligible[0]
    for candidate in eligible[1:]:
        if candidate["min_vram_mb"] > chosen["min_vram_mb"]:
            chosen = candidate

    if chosen["min_vram_mb"] == 0:
        nonzero = [p["min_vram_mb"] for p in validated["profiles"] if p["min_vram_mb"] > 0]
        if nonzero:
            why = f"below {min(nonzero)} MB (fallback tier)"
        else:
            why = "fallback tier"
    else:
        why = f"{chosen['min_vram_mb']} MB or more of VRAM"

    warnings: list[str] = []
    if ram_gb < MIN_RAM_GB:
        warnings.append(LOW_RAM_WARNING)

    return {
        "schema": SCHEMA,
        "name": chosen["name"],
        "env": dict(chosen["env"]),
        "why": why,
        "warnings": warnings,
    }


def format_profiles_table(config: dict[str, Any]) -> str:
    validated = validate_config(config)
    rows: list[tuple[str, str, str, str]] = []
    for p in validated["profiles"]:
        env_str = " ".join(f"{k}={v}" for k, v in p["env"].items())
        rows.append((str(p["name"]), str(p["label"]), f"{p['min_vram_mb']} MB", env_str))

    headers = ("NAME", "LABEL", "MIN VRAM", "ENV")
    widths = [
        max(len(headers[i]), *(len(r[i]) for r in rows))
        for i in range(4)
    ]

    def fmt_row(cols: tuple[str, str, str, str]) -> str:
        return "  ".join(cols[i].ljust(widths[i]) for i in range(4)).rstrip()

    lines = [
        fmt_row(headers),
        fmt_row(tuple("-" * w for w in widths)),
        *(fmt_row(r) for r in rows),
    ]
    return "\n".join(lines)


def run_self_test(config_path: Path = DEFAULT_CONFIG_PATH) -> int:
    passed = 0
    total = 0

    def check(name: str, fn) -> None:
        nonlocal passed, total
        total += 1
        try:
            fn()
            passed += 1
        except AssertionError as exc:
            print(f"FAIL [{name}]: {exc}", file=sys.stderr)

    cfg = load_config(config_path)

    boundaries = [
        (12000, "12gb", "11000 MB or more of VRAM"),
        (11000, "12gb", "11000 MB or more of VRAM"),
        (10999, "10gb", "9500 MB or more of VRAM"),
        (9500, "10gb", "9500 MB or more of VRAM"),
        (9499, "8gb", "below 9500 MB (fallback tier)"),
        (1, "8gb", "below 9500 MB (fallback tier)"),
    ]

    for vram, expected, expected_why in boundaries:
        def _test_boundary(v: int = vram, exp: str = expected, why: str = expected_why) -> None:
            res = detect_profile(cfg, vram_mb=v, ram_gb=32)
            assert res["schema"] == SCHEMA
            assert res["name"] == exp, f"{v} MB -> expected {exp}, got {res['name']}"
            assert res["why"] == why, f"{v} MB -> expected why {why!r}, got {res['why']!r}"
            assert res["warnings"] == [], f"unexpected warnings at 32 GB RAM: {res['warnings']}"
            assert set(res["env"].keys()).issubset(ALLOWED_ENV_KEYS)

        check(f"boundary {vram} MB -> {expected}", _test_boundary)

    def test_non_positive_usage_error() -> None:
        for bad_args in (
            ["detect", "--vram-mb", "0", "--ram-gb", "32"],
            ["detect", "--vram-mb", "-100", "--ram-gb", "32"],
            ["detect", "--vram-mb", "12000", "--ram-gb", "0"],
            ["detect", "--vram-mb", "12000", "--ram-gb", "-8"],
        ):
            exited_code = None
            stderr_buf = io.StringIO()
            try:
                with contextlib.redirect_stderr(stderr_buf):
                    main(["--config", str(config_path), *bad_args])
            except SystemExit as exc:
                exited_code = exc.code
            assert exited_code == 2, f"{bad_args} expected exit 2, got {exited_code}"
            assert stderr_buf.getvalue().strip(), f"{bad_args} must print a usage error to stderr"

    def test_low_ram_warning() -> None:
        res = detect_profile(cfg, vram_mb=12227, ram_gb=16)
        assert res["name"] == "12gb", "low RAM must never change selected profile"
        assert LOW_RAM_WARNING in res["warnings"], f"missing RAM warning: {res['warnings']}"

    def test_tie_first_listed_wins() -> None:
        tied = {
            "schema": SCHEMA,
            "profiles": [
                {"name": "first-10", "label": "First", "min_vram_mb": 9500, "env": {"PLUTO_TEXTURE_MAX": 768}},
                {"name": "second-10", "label": "Second", "min_vram_mb": 9500, "env": {"PLUTO_TEXTURE_MAX": 512}},
            ],
        }
        res = detect_profile(tied, vram_mb=10000, ram_gb=32)
        assert res["name"] == "first-10", f"tie should go to first listed, got {res['name']}"

    def test_reject_unknown_env_key() -> None:
        bad = {
            "schema": SCHEMA,
            "profiles": [
                {
                    "name": "typo",
                    "label": "Bad key",
                    "min_vram_mb": 0,
                    "env": {"PLUTO_TEXTURE_MAX": 512, "PLUTO_TYPO_SETTING": 1},
                }
            ],
        }
        raised = False
        try:
            validate_config(bad)
        except ValueError as exc:
            raised = "PLUTO_TYPO_SETTING" in str(exc)
        assert raised, "unknown env key must raise ValueError"

    def test_list_output() -> None:
        table = format_profiles_table(cfg)
        for name in ("12gb", "10gb", "8gb"):
            assert name in table, f"list output missing {name}"

    check("vram/ram <= 0 exits 2 with usage error", test_non_positive_usage_error)
    check("RAM warning at 16 GB preserves profile", test_low_ram_warning)
    check("tie-break picks first listed", test_tie_first_listed_wins)
    check("unknown env key rejected", test_reject_unknown_env_key)
    check("list table formats all profiles", test_list_output)

    print(f"profiles.py: self-test {passed}/{total}")
    return 0 if passed == total else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Resolve Pluto hardware profiles from profiles.json.")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH, help="Path to profiles.json")
    parser.add_argument("--self-test", action="store_true", help="Run built-in self-tests")

    sub = parser.add_subparsers(dest="command")

    detect_p = sub.add_parser("detect", help="Detect profile for given VRAM and system RAM")
    detect_p.add_argument("--vram-mb", type=int, required=True, help="Card VRAM in MB (must be > 0)")
    detect_p.add_argument("--ram-gb", type=int, required=True, help="System RAM in GB (must be > 0)")

    sub.add_parser("list", help="List available profiles as a table")

    args = parser.parse_args(argv)

    if args.self_test:
        return run_self_test(args.config)

    if args.command == "detect":
        if args.vram_mb <= 0:
            parser.error("--vram-mb must be greater than 0")
        if args.ram_gb <= 0:
            parser.error("--ram-gb must be greater than 0")
        cfg = load_config(args.config)
        result = detect_profile(cfg, vram_mb=args.vram_mb, ram_gb=args.ram_gb)
        print(json.dumps(result, indent=2))
        return 0

    if args.command == "list":
        cfg = load_config(args.config)
        print(format_profiles_table(cfg))
        return 0

    parser.print_help(sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
