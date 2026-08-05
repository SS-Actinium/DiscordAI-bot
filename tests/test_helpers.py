"""Unit tests for pure helpers (no Discord token required)."""

from helpers import (
    __version__,
    anonymize_lines,
    collect_keys,
    env_bool,
    env_int,
    is_allowed_image_mime,
    is_key_exhausted_error,
    mask_key,
    parse_id_set,
    pick_meme_image,
    sanitize_log_text,
    split_discord,
    truncate,
    SlidingWindowBudget,
    TTLCache,
)


def test_version_semver_shape():
    parts = __version__.split(".")
    assert len(parts) == 3
    assert all(p.isdigit() for p in parts)


def test_env_int_defaults():
    assert env_int(None, 10) == 10
    assert env_int("", 10) == 10
    assert env_int("  ", 10) == 10
    assert env_int("7", 10) == 7
    assert env_int("nope", 10) == 10


def test_env_bool():
    assert env_bool("true") is True
    assert env_bool("0") is False
    assert env_bool(None, True) is True
    assert env_bool("maybe", False) is False


def test_parse_id_set():
    assert parse_id_set("1, 2;3") == {1, 2, 3}
    assert parse_id_set("") == set()
    assert parse_id_set("x,4") == {4}


def test_collect_keys():
    env = {
        "GEMINI_API_KEY": "a,b",
        "GEMINI_API_KEY_2": "c",
        "GEMINI_API_KEY_3": "a",
    }
    keys = collect_keys(env.get, "GEMINI_API_KEY", numbered_prefix="GEMINI_API_KEY")
    assert keys == ["a", "b", "c"]


def test_mask_and_sanitize():
    assert mask_key("short") == "****"
    assert mask_key("abcdefghij").startswith("abcd")
    s = sanitize_log_text("Authorization: Bearer sk-abcdefghijklmnopqrstuvwxyz")
    assert "sk-abcdefghijklmnopqrstuvwxyz" not in s
    assert "***" in s or "****" in s


def test_truncate_split():
    assert truncate("hi", 10) == "hi"
    assert "truncated" in truncate("x" * 100, 40)
    parts = split_discord("a" * 2500, 2000)
    assert len(parts) == 2
    assert len(parts[0]) == 2000


def test_mime_and_meme():
    assert is_allowed_image_mime("image/png")
    assert not is_allowed_image_mime("application/pdf")
    url = pick_meme_image(
        {"url": "https://x.test/a.png", "preview": []},
        (".png", ".jpg"),
    )
    assert url.endswith(".png")


def test_exhausted_error():
    class E(Exception):
        status_code = 429

    assert is_key_exhausted_error(E("nope"))
    assert not is_key_exhausted_error(ValueError("Empty Gemini response"))


def test_ttl_cache_lru():
    c = TTLCache(max_size=2)
    c.set(1, 999999)
    c.set(2, 999999)
    c.set(3, 999999)
    assert c.get_expiry(1) == 0.0
    assert c.get_expiry(2) > 0
    assert c.get_expiry(3) > 0


def test_budget_window():
    b = SlidingWindowBudget(2, window_seconds=60)
    assert b.allow(1)[0] is True
    assert b.allow(1)[0] is True
    ok, retry = b.allow(1)
    assert ok is False
    assert retry > 0
    assert b.remaining(1) == 0


def test_anonymize():
    lines = anonymize_lines([("Alice", "hi"), ("Bob", "yo"), ("Alice", "again")])
    assert lines[0].startswith("User A:")
    assert lines[1].startswith("User B:")
    assert lines[2].startswith("User A:")
