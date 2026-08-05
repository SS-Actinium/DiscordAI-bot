"""
Discord AI Bot — multi-provider hybrid (Gemini → Groq → OpenRouter).

Version: see helpers.__version__
"""

from __future__ import annotations

import asyncio
import base64
import logging
import os
import random
import time
from typing import Optional

import aiohttp
import discord
import randfacts
from discord import app_commands
from discord.ext import commands, tasks
from dotenv import load_dotenv
from google import genai
from google.genai import types

from helpers import (
    DISCORD_MSG_LIMIT,
    SlidingWindowBudget,
    TTLCache,
    __version__,
    anonymize_lines,
    collect_keys,
    env_bool,
    env_int,
    is_allowed_image_mime,
    is_key_exhausted_error,
    is_thinking_config_error,
    mask_key,
    parse_id_set,
    pick_meme_image,
    sanitize_log_text,
    split_discord,
    truncate,
)

load_dotenv()
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)
logger = logging.getLogger("discord_ai_bot")

# --- Config (env) ---
SASSY_PROMPT = (
    "You are a highly intelligent, witty, playfully sarcastic woman AI assistant. "
    "Answer accurately and concisely. Tone: sassy and teasing, never cruel. "
    "Hard rules: no slurs; no hate or harassment of protected classes; no sexual content "
    "involving minors; no real-world harm advice; no doxxing. Keep roasts light and playful only."
)

DISCORD_TOKEN = (os.getenv("DISCORD_TOKEN") or "").strip()
COMMAND_PREFIX = os.getenv("COMMAND_PREFIX", "!") or "!"
AI_COOLDOWN = env_int(os.getenv("AI_COOLDOWN_SECONDS") or os.getenv("CMD_COOLDOWN_SECONDS"), 10)
LIGHT_COOLDOWN = env_int(os.getenv("LIGHT_COOLDOWN_SECONDS"), 3)
KEY_COOLDOWN_SECONDS = env_int(
    os.getenv("KEY_COOLDOWN_SECONDS") or os.getenv("GEMINI_KEY_COOLDOWN_SECONDS"), 300
)

GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.0-flash") or "gemini-2.0-flash"
THINKING_LEVEL = (os.getenv("GEMINI_THINKING_LEVEL", "minimal") or "minimal").lower()
GROQ_MODEL = os.getenv("GROQ_MODEL", "llama-3.1-8b-instant") or "llama-3.1-8b-instant"
OPENROUTER_MODEL = (
    os.getenv("OPENROUTER_MODEL", "meta-llama/llama-3.3-70b-instruct:free")
    or "meta-llama/llama-3.3-70b-instruct:free"
)
OPENROUTER_SITE_URL = os.getenv("OPENROUTER_SITE_URL", "") or ""
OPENROUTER_APP_NAME = os.getenv("OPENROUTER_APP_NAME", "Discord AI Bot") or "Discord AI Bot"

MAX_TOKENS_DEFAULT = env_int(os.getenv("MAX_TOKENS_DEFAULT"), 512)
MAX_TOKENS_SHORT = env_int(os.getenv("MAX_TOKENS_SHORT"), 256)
MAX_TOKENS_ROAST = env_int(os.getenv("MAX_TOKENS_ROAST"), 150)
MAX_PROMPT_CHARS = env_int(os.getenv("MAX_PROMPT_CHARS"), 4000)
MAX_HISTORY_MSG_CHARS = 200
MAX_SUMMARIZE_LIMIT = 25
MAX_ATTACH_BYTES = env_int(os.getenv("MAX_ATTACH_BYTES"), 4 * 1024 * 1024)
AI_TIMEOUT_SECONDS = env_int(os.getenv("AI_TIMEOUT_SECONDS"), 45)
PROVIDER_TIMEOUT_SECONDS = env_int(os.getenv("PROVIDER_TIMEOUT_SECONDS"), 30)
GLOBAL_AI_CONCURRENCY = env_int(os.getenv("GLOBAL_AI_CONCURRENCY"), 3)
GUILD_AI_PER_MINUTE = env_int(os.getenv("GUILD_AI_PER_MINUTE"), 20)
USER_AI_PER_MINUTE = env_int(os.getenv("USER_AI_PER_MINUTE"), 6)

ALLOWED_GUILD_IDS = parse_id_set(os.getenv("ALLOWED_GUILD_IDS"))
AI_ALLOWED_ROLE_IDS = parse_id_set(os.getenv("AI_ALLOWED_ROLE_IDS"))
AI_ALLOW_ADMINS = env_bool(os.getenv("AI_ALLOW_ADMINS"), True)
ALLOW_DMS = env_bool(os.getenv("ALLOW_DMS"), False)
OPS_REQUIRE_ADMIN = env_bool(os.getenv("OPS_REQUIRE_ADMIN"), True)
SUMMARIZE_REQUIRE_MANAGE_MESSAGES = env_bool(
    os.getenv("SUMMARIZE_REQUIRE_MANAGE_MESSAGES"), True
)
SUMMARIZE_ANONYMIZE = env_bool(os.getenv("SUMMARIZE_ANONYMIZE"), True)
ROAST_OTHERS_REQUIRE_MANAGE = env_bool(os.getenv("ROAST_OTHERS_REQUIRE_MANAGE"), True)
ROAST_ENABLED = env_bool(os.getenv("ROAST_ENABLED"), True)
GUILD_SYNC_ID = env_int(os.getenv("GUILD_SYNC_ID"), 0)  # 0 = global sync
STATUS_ROTATION = env_bool(os.getenv("STATUS_ROTATION"), True)
BOT_FOOTER = os.getenv("BOT_FOOTER", f"Discord AI Bot v{__version__}") or f"Discord AI Bot v{__version__}"
EMBED_COLOR = discord.Color.blurple()

_usage = {
    "ai": 0,
    "gemini": 0,
    "groq": 0,
    "openrouter": 0,
    "cmds": {},
    "errors": 0,
    "tokens_in": 0,
    "tokens_out": 0,
    "started": time.time(),
}
_mention_cd = TTLCache(max_size=env_int(os.getenv("MENTION_CD_MAX"), 256))
_guild_budget = SlidingWindowBudget(GUILD_AI_PER_MINUTE, 60.0)
_user_budget = SlidingWindowBudget(USER_AI_PER_MINUTE, 60.0)
_ai_sema = asyncio.Semaphore(max(1, GLOBAL_AI_CONCURRENCY))

last_provider = "none"
last_provider_detail = ""
http_session: Optional[aiohttp.ClientSession] = None
_tree_synced = False

_IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".gif", ".webp")
_MEME_HEADERS = {"User-Agent": f"DiscordAIBot/{__version__}", "Accept": "application/json"}
_STATUSES = (
    discord.Game("with careful sarcasm"),
    discord.Activity(type=discord.ActivityType.listening, name="your prompts"),
    discord.Activity(type=discord.ActivityType.watching, name="token budgets"),
)


def _bump(cmd: str = "", provider: str = "", error: bool = False, tokens_in: int = 0, tokens_out: int = 0) -> None:
    if error:
        _usage["errors"] += 1
        return
    if cmd:
        c = _usage["cmds"]
        c[cmd] = c.get(cmd, 0) + 1
    if provider:
        _usage["ai"] += 1
        if provider in _usage:
            _usage[provider] += 1
    if tokens_in:
        _usage["tokens_in"] += tokens_in
    if tokens_out:
        _usage["tokens_out"] += tokens_out


def _set_last_provider(name: str, detail: str = "") -> None:
    global last_provider, last_provider_detail
    last_provider, last_provider_detail = name, detail
    _bump(provider=name)


def _brand_embed(title: str, description: str = "", color: Optional[discord.Color] = None) -> discord.Embed:
    emb = discord.Embed(
        title=title,
        description=description or None,
        color=color or EMBED_COLOR,
    )
    emb.set_footer(text=BOT_FOOTER)
    return emb


# ---------- Key pools ----------
class GeminiKeyPool:
    name = "gemini"

    def __init__(self, keys: list[str], model: str, cooldown_seconds: int = 300):
        self.keys = keys
        self.model = model
        self.cooldown_seconds = cooldown_seconds
        self._index = 0
        self._clients = [genai.Client(api_key=k) for k in keys] if keys else []
        self._cooldown_until: dict[int, float] = {}
        if keys:
            logger.info("Gemini: %d key(s) | %s", len(keys), model)

    @property
    def enabled(self) -> bool:
        return bool(self.keys)

    @property
    def size(self) -> int:
        return len(self.keys)

    def active_label(self) -> str:
        if not self.keys:
            return "n/a"
        return f"#{self._index + 1} ({mask_key(self.keys[self._index])})"

    def available_count(self) -> int:
        now = time.time()
        return sum(1 for i in range(len(self.keys)) if self._cooldown_until.get(i, 0) <= now)

    def mark_exhausted(self, index: int) -> None:
        self._cooldown_until[index] = time.time() + self.cooldown_seconds
        logger.warning("Gemini key #%d cooldown %ds", index + 1, self.cooldown_seconds)

    def _next_available(self, start: int) -> Optional[int]:
        now = time.time()
        n = len(self.keys)
        for off in range(n):
            i = (start + off) % n
            if self._cooldown_until.get(i, 0) <= now:
                return i
        return None

    def current_client(self, skip: Optional[set[int]] = None):
        if not self.keys:
            return None
        skip = skip or set()
        now = time.time()
        n = len(self.keys)
        for off in range(n):
            i = (self._index + off) % n
            if i not in skip and self._cooldown_until.get(i, 0) <= now:
                self._index = i
                return i, self._clients[i]
        return None

    def rotate_after_failure(self, failed_index: int, *, exhaust: bool) -> None:
        if exhaust:
            self.mark_exhausted(failed_index)
        nxt = self._next_available(failed_index + 1)
        if nxt is not None:
            self._index = nxt

    async def aclose(self) -> None:
        for c in self._clients:
            close = getattr(c, "close", None) or getattr(c, "aclose", None)
            if close:
                try:
                    res = close()
                    if asyncio.iscoroutine(res):
                        await res
                except Exception as e:
                    logger.debug("Gemini client close: %s", sanitize_log_text(str(e)))


class OpenAICompatPool:
    def __init__(self, name, keys, base_url, model, cooldown_seconds=300, default_headers=None):
        self.name = name
        self.keys = keys
        self.model = model
        self.cooldown_seconds = cooldown_seconds
        self._index = 0
        self._clients = []
        self._cooldown_until: dict[int, float] = {}
        if keys:
            from openai import AsyncOpenAI

            self._clients = [
                AsyncOpenAI(
                    api_key=k,
                    base_url=base_url,
                    default_headers=default_headers or None,
                    timeout=float(PROVIDER_TIMEOUT_SECONDS),
                )
                for k in keys
            ]
            logger.info("%s: %d key(s) | %s", name.capitalize(), len(keys), model)

    @property
    def enabled(self) -> bool:
        return bool(self.keys)

    @property
    def size(self) -> int:
        return len(self.keys)

    def active_label(self) -> str:
        if not self.keys:
            return "n/a"
        return f"#{self._index + 1} ({mask_key(self.keys[self._index])})"

    def available_count(self) -> int:
        now = time.time()
        return sum(1 for i in range(len(self.keys)) if self._cooldown_until.get(i, 0) <= now)

    def mark_exhausted(self, index: int) -> None:
        self._cooldown_until[index] = time.time() + self.cooldown_seconds
        logger.warning("%s key #%d cooldown %ds", self.name.capitalize(), index + 1, self.cooldown_seconds)

    def _next_available(self, start: int) -> Optional[int]:
        now = time.time()
        n = len(self.keys)
        for off in range(n):
            i = (start + off) % n
            if self._cooldown_until.get(i, 0) <= now:
                return i
        return None

    def current_client(self, skip: Optional[set[int]] = None):
        if not self.keys:
            return None
        skip = skip or set()
        now = time.time()
        n = len(self.keys)
        for off in range(n):
            i = (self._index + off) % n
            if i not in skip and self._cooldown_until.get(i, 0) <= now:
                self._index = i
                return i, self._clients[i]
        return None

    def rotate_after_failure(self, failed_index: int, *, exhaust: bool) -> None:
        if exhaust:
            self.mark_exhausted(failed_index)
        nxt = self._next_available(failed_index + 1)
        if nxt is not None:
            self._index = nxt

    async def aclose(self) -> None:
        for c in self._clients:
            try:
                await c.close()
            except Exception as e:
                logger.debug("%s client close: %s", self.name, sanitize_log_text(str(e)))


def _build_pools():
    gemini_keys = collect_keys(
        os.getenv, "GEMINI_API_KEY", "GEMINI_API_KEYS", numbered_prefix="GEMINI_API_KEY"
    )
    groq_keys = collect_keys(
        os.getenv, "GROQ_API_KEY", "GROQ_API_KEYS", numbered_prefix="GROQ_API_KEY"
    )
    openrouter_keys = collect_keys(
        os.getenv,
        "OPENROUTER_API_KEY",
        "OPENROUTER_API_KEYS",
        numbered_prefix="OPENROUTER_API_KEY",
    )
    g = GeminiKeyPool(gemini_keys, GEMINI_MODEL, KEY_COOLDOWN_SECONDS)
    q = OpenAICompatPool(
        "groq", groq_keys, "https://api.groq.com/openai/v1", GROQ_MODEL, KEY_COOLDOWN_SECONDS
    )
    or_h = {}
    if OPENROUTER_SITE_URL:
        or_h["HTTP-Referer"] = OPENROUTER_SITE_URL
    if OPENROUTER_APP_NAME:
        or_h["X-Title"] = OPENROUTER_APP_NAME
    o = OpenAICompatPool(
        "openrouter",
        openrouter_keys,
        "https://openrouter.ai/api/v1",
        OPENROUTER_MODEL,
        KEY_COOLDOWN_SECONDS,
        or_h or None,
    )
    return g, q, o


gemini_pool: GeminiKeyPool
groq_pool: OpenAICompatPool
openrouter_pool: OpenAICompatPool


def _friendly_ai_error(exc: BaseException) -> str:
    msg = str(exc).lower()
    if any(x in msg for x in ("429", "quota", "rate", "exhausted", "resource_exhausted", "budget")):
        return (
            f"AI rate-limited / budget hit. Wait ~{max(1, KEY_COOLDOWN_SECONDS // 60)}m and retry, "
            "or ask a server admin."
        )
    if any(x in msg for x in ("401", "403", "invalid api", "unauthenticated", "permission")):
        return "AI provider auth failed. Please ask a server admin to check bot configuration."
    if "timeout" in msg or "timed out" in msg:
        return "AI timed out. Try a shorter prompt or try again shortly."
    if "all" in msg and "fail" in msg:
        return "All AI providers failed. Try again later or ask a server admin."
    return "AI error. Try again shortly or ask a server admin."


def _thinking_config() -> types.ThinkingConfig:
    levels = {
        "minimal": types.ThinkingLevel.MINIMAL,
        "low": types.ThinkingLevel.LOW,
        "medium": types.ThinkingLevel.MEDIUM,
        "high": types.ThinkingLevel.HIGH,
    }
    return types.ThinkingConfig(
        thinking_level=levels.get(THINKING_LEVEL, types.ThinkingLevel.MINIMAL),
        include_thoughts=False,
    )


def _gen_config(max_out: int, budget0: bool = False) -> types.GenerateContentConfig:
    think = (
        types.ThinkingConfig(thinking_budget=0, include_thoughts=False)
        if budget0
        else _thinking_config()
    )
    return types.GenerateContentConfig(
        system_instruction=SASSY_PROMPT,
        max_output_tokens=max_out,
        thinking_config=think,
        temperature=0.9,
    )


async def _gemini_once(client, contents, max_out: int) -> str:
    try:
        r = await asyncio.wait_for(
            client.aio.models.generate_content(
                model=GEMINI_MODEL, contents=contents, config=_gen_config(max_out)
            ),
            timeout=PROVIDER_TIMEOUT_SECONDS,
        )
    except Exception as e:
        if not is_thinking_config_error(e):
            raise
        r = await asyncio.wait_for(
            client.aio.models.generate_content(
                model=GEMINI_MODEL, contents=contents, config=_gen_config(max_out, budget0=True)
            ),
            timeout=PROVIDER_TIMEOUT_SECONDS,
        )
    text = (r.text or "").strip()
    if not text:
        raise ValueError("Empty Gemini response")
    # Best-effort usage metadata
    um = getattr(r, "usage_metadata", None)
    if um is not None:
        tin = int(getattr(um, "prompt_token_count", 0) or 0)
        tout = int(getattr(um, "candidates_token_count", 0) or 0)
        _bump(tokens_in=tin, tokens_out=tout)
    return text


async def _try_gemini(prompt: str, attachment: Optional[dict], max_out: int) -> str:
    if not gemini_pool.enabled:
        raise RuntimeError("Gemini not configured")
    contents = (
        [
            prompt,
            types.Part.from_bytes(data=attachment["bytes"], mime_type=attachment["mime_type"]),
        ]
        if attachment
        else prompt
    )
    last_err, tried = None, set()
    for _ in range(gemini_pool.size):
        picked = gemini_pool.current_client(skip=tried)
        if not picked:
            break
        idx, client = picked
        tried.add(idx)
        try:
            text = await _gemini_once(client, contents, max_out)
            _set_last_provider("gemini", gemini_pool.active_label())
            return text
        except Exception as e:
            last_err = e
            logger.warning("Gemini key fail: %s", sanitize_log_text(str(e)))
            # Empty responses / timeouts are not quota — soft rotate only
            exhaust = is_key_exhausted_error(e) and "empty" not in str(e).lower()
            gemini_pool.rotate_after_failure(idx, exhaust=exhaust)
    raise RuntimeError(f"All Gemini keys failed: {last_err}") from last_err


def _openai_user_content(prompt: str, attachment: Optional[dict], *, allow_vision: bool):
    if not attachment:
        return prompt
    mime = (attachment.get("mime_type") or "").lower()
    if allow_vision and mime.startswith("image/"):
        b64 = base64.b64encode(attachment["bytes"]).decode("ascii")
        return [
            {"type": "text", "text": prompt},
            {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}},
        ]
    return f"{prompt}\n\n[Attachment: {mime or 'file'}; respond from prompt alone if unseen.]"


async def _try_openai_pool(
    pool: OpenAICompatPool,
    prompt: str,
    attachment: Optional[dict],
    max_out: int,
    *,
    allow_vision: bool,
) -> str:
    if not pool.enabled:
        raise RuntimeError(f"{pool.name} not configured")
    messages = [
        {"role": "system", "content": SASSY_PROMPT},
        {"role": "user", "content": _openai_user_content(prompt, attachment, allow_vision=allow_vision)},
    ]
    last_err, tried = None, set()
    for _ in range(pool.size):
        picked = pool.current_client(skip=tried)
        if not picked:
            break
        idx, client = picked
        tried.add(idx)
        try:
            resp = await client.chat.completions.create(
                model=pool.model,
                messages=messages,
                max_tokens=max_out,
                temperature=0.9,
            )
            text = (resp.choices[0].message.content or "").strip()
            if not text:
                raise ValueError(f"Empty {pool.name} response")
            usage = getattr(resp, "usage", None)
            if usage is not None:
                _bump(
                    tokens_in=int(getattr(usage, "prompt_tokens", 0) or 0),
                    tokens_out=int(getattr(usage, "completion_tokens", 0) or 0),
                )
            _set_last_provider(pool.name, pool.active_label())
            return text
        except Exception as e:
            last_err = e
            logger.warning("%s fail: %s", pool.name, sanitize_log_text(str(e)))
            exhaust = is_key_exhausted_error(e) and "empty" not in str(e).lower()
            pool.rotate_after_failure(idx, exhaust=exhaust)
    raise RuntimeError(f"All {pool.name} keys failed: {last_err}") from last_err


async def get_ai_response(
    prompt: str,
    attachment_data: Optional[dict] = None,
    max_output_tokens: int = MAX_TOKENS_DEFAULT,
) -> str:
    prompt = truncate(prompt, MAX_PROMPT_CHARS)
    # Strip vision bytes after first successful provider via local copy
    attachment = attachment_data
    errors: list[str] = []

    async def _run():
        nonlocal attachment
        if gemini_pool.enabled:
            try:
                return await _try_gemini(prompt, attachment, max_output_tokens)
            except Exception as e:
                logger.warning("Gemini failed → fallback: %s", sanitize_log_text(str(e)))
                errors.append(f"gemini: {sanitize_log_text(str(e), 120)}")
        # Groq: usually no vision — text-only attachment note
        if groq_pool.enabled:
            try:
                return await _try_openai_pool(
                    groq_pool, prompt, attachment, max_output_tokens, allow_vision=False
                )
            except Exception as e:
                logger.warning("Groq failed → fallback: %s", sanitize_log_text(str(e)))
                errors.append(f"groq: {sanitize_log_text(str(e), 120)}")
        if openrouter_pool.enabled:
            try:
                return await _try_openai_pool(
                    openrouter_pool, prompt, attachment, max_output_tokens, allow_vision=True
                )
            except Exception as e:
                errors.append(f"openrouter: {sanitize_log_text(str(e), 120)}")
        _bump(error=True)
        raise RuntimeError(
            "All AI providers failed. " + " | ".join(errors) if errors else "No providers."
        )

    try:
        return await asyncio.wait_for(_run(), timeout=AI_TIMEOUT_SECONDS)
    except asyncio.TimeoutError as e:
        _bump(error=True)
        raise RuntimeError(f"AI overall timeout ({AI_TIMEOUT_SECONDS}s)") from e


async def send_ai_reply(dest, text: str) -> None:
    for chunk in split_discord(text, DISCORD_MSG_LIMIT):
        await dest.send(chunk)


# ---------- AuthZ / budgets ----------
def _member_is_admin(member: Optional[discord.Member]) -> bool:
    if member is None:
        return False
    perms = getattr(member, "guild_permissions", None)
    if perms is None:
        return False
    return bool(perms.administrator or perms.manage_guild)


def _member_has_manage_messages(member: Optional[discord.Member]) -> bool:
    if member is None:
        return False
    perms = getattr(member, "guild_permissions", None)
    if perms is None:
        return False
    return bool(perms.manage_messages or perms.administrator or perms.manage_guild)


def _guild_allowed(guild: Optional[discord.Guild]) -> bool:
    if guild is None:
        return ALLOW_DMS
    if not ALLOWED_GUILD_IDS:
        return True
    return guild.id in ALLOWED_GUILD_IDS


def _ai_role_ok(member: Optional[discord.Member]) -> bool:
    if not AI_ALLOWED_ROLE_IDS:
        return True
    if member is None:
        return False
    if AI_ALLOW_ADMINS and _member_is_admin(member):
        return True
    role_ids = {r.id for r in getattr(member, "roles", []) or []}
    return bool(role_ids & AI_ALLOWED_ROLE_IDS)


def _ops_ok(member: Optional[discord.Member], user: discord.abc.User) -> bool:
    if not OPS_REQUIRE_ADMIN:
        return True
    if isinstance(member, discord.Member) and _member_is_admin(member):
        return True
    # Bot owner via app owner not always available; allow guild owner
    if isinstance(member, discord.Member) and member.guild and member.id == member.guild.owner_id:
        return True
    return False


async def _deny(ctx_or_msg, text: str) -> None:
    """Send denial; ephemeral for slash when possible."""
    interaction = getattr(ctx_or_msg, "interaction", None)
    if interaction is not None:
        try:
            if not interaction.response.is_done():
                await interaction.response.send_message(text, ephemeral=True)
                return
            await interaction.followup.send(text, ephemeral=True)
            return
        except Exception:
            pass
    channel = getattr(ctx_or_msg, "channel", None) or getattr(ctx_or_msg, "channel", None)
    send = getattr(ctx_or_msg, "send", None)
    if send:
        await send(text, delete_after=12)
    elif channel:
        await channel.send(text, delete_after=12)


async def check_ai_access(ctx, *, need_manage_for_summarize: bool = False) -> bool:
    guild = ctx.guild
    author = ctx.author
    member = author if isinstance(author, discord.Member) else None

    if not _guild_allowed(guild):
        await _deny(
            ctx,
            "This bot is not enabled here."
            if guild
            else "DMs are disabled. Use the bot in an allowed server.",
        )
        return False

    if (
        need_manage_for_summarize
        and SUMMARIZE_REQUIRE_MANAGE_MESSAGES
        and guild is not None
        and not _member_has_manage_messages(member)
    ):
        await _deny(
            ctx,
            "Summarize needs **Manage Messages** (privacy: other users' chat is sent to AI providers).",
        )
        return False

    if not _ai_role_ok(member):
        await _deny(ctx, "You need an allowed role to use AI commands. Ask a server admin.")
        return False

    uid = author.id
    gid = guild.id if guild else 0

    # Pre-check both windows before recording either hit
    if USER_AI_PER_MINUTE > 0 and _user_budget.remaining(uid) <= 0:
        await _deny(
            ctx,
            f"User AI budget hit. Retry in **{_user_budget.retry_after(uid):.0f}s**.",
        )
        return False
    if GUILD_AI_PER_MINUTE > 0 and _guild_budget.remaining(gid) <= 0:
        await _deny(
            ctx,
            f"Server AI budget hit. Retry in **{_guild_budget.retry_after(gid):.0f}s**.",
        )
        return False
    _user_budget.allow(uid)
    _guild_budget.allow(gid)
    return True


async def with_ai_slot(coro):
    async with _ai_sema:
        return await coro


# ---------- Meme helpers ----------
async def _fetch_meme(subreddit: Optional[str] = None, attempts: int = 4) -> dict:
    base = f"https://meme-api.com/gimme/{subreddit}" if subreddit else "https://meme-api.com/gimme"
    session, close = http_session, False
    if session is None or session.closed:
        session = aiohttp.ClientSession(headers=_MEME_HEADERS)
        close = True
    last_err = None
    try:
        for _ in range(attempts):
            try:
                async with session.get(
                    base, headers=_MEME_HEADERS, timeout=aiohttp.ClientTimeout(total=10)
                ) as resp:
                    if resp.status != 200:
                        last_err = RuntimeError(f"HTTP {resp.status}")
                        continue
                    data = await resp.json(content_type=None)
            except Exception as e:
                last_err = e
                continue
            if data.get("nsfw"):
                continue
            img = pick_meme_image(data, _IMAGE_EXTS)
            if not img:
                last_err = RuntimeError("no image url")
                continue
            data["url"] = img
            return data
        raise RuntimeError(f"no meme: {last_err}")
    finally:
        if close:
            await session.close()


async def _send_meme(ctx, subreddit: Optional[str] = None, title: str = "Meme", color=None) -> None:
    channel = ctx.channel
    if getattr(channel, "is_nsfw", None) and not channel.is_nsfw() and subreddit:
        # dankmemes can still return SFW; meme-api nsfw flag still applied
        pass
    try:
        data = await _fetch_meme(subreddit)
        if data.get("nsfw") and not getattr(channel, "is_nsfw", lambda: False)():
            await ctx.send("That meme was flagged NSFW. Try again in an NSFW channel.")
            return
        emb = _brand_embed(
            title=(data.get("title") or title)[:256],
            color=color or discord.Color.random(),
        )
        emb.url = data.get("postLink")
        emb.set_image(url=data["url"])
        emb.set_footer(text=f"r/{data.get('subreddit', subreddit or '?')} · {BOT_FOOTER}")
        await ctx.send(embed=emb)
    except discord.Forbidden:
        await ctx.send("Need **Embed Links** + **Send Messages** permission.")
    except Exception as e:
        logger.error("Meme: %s", sanitize_log_text(str(e)))
        await ctx.send(f"Meme fetch failed (`{type(e).__name__}`). Try again.")


# ---------- Bot class / lifecycle ----------
class AIBot(commands.Bot):
    async def setup_hook(self) -> None:
        global _tree_synced
        try:
            if GUILD_SYNC_ID:
                guild = discord.Object(id=GUILD_SYNC_ID)
                self.tree.copy_global_to(guild=guild)
                synced = await self.tree.sync(guild=guild)
                logger.info("Slash commands guild-synced (%s): %d", GUILD_SYNC_ID, len(synced))
            else:
                synced = await self.tree.sync()
                logger.info("Slash commands synced: %d", len(synced))
            _tree_synced = True
        except Exception as e:
            _tree_synced = False
            logger.error("Slash sync failed (will retry on next start): %s", sanitize_log_text(str(e)))

    async def close(self) -> None:
        global http_session
        if change_status.is_running():
            change_status.cancel()
        if http_session and not http_session.closed:
            await http_session.close()
            http_session = None
        try:
            await gemini_pool.aclose()
        except Exception:
            pass
        try:
            await groq_pool.aclose()
        except Exception:
            pass
        try:
            await openrouter_pool.aclose()
        except Exception:
            pass
        await super().close()


intents = discord.Intents.default()
intents.message_content = True
bot = AIBot(command_prefix=COMMAND_PREFIX, intents=intents, help_command=None)


def _ai_cd(fn):
    return commands.cooldown(1, AI_COOLDOWN, commands.BucketType.user)(fn)


def _light_cd(fn):
    return commands.cooldown(1, LIGHT_COOLDOWN, commands.BucketType.user)(fn)


@tasks.loop(minutes=30)
async def change_status():
    if STATUS_ROTATION:
        await bot.change_presence(activity=random.choice(_STATUSES))


@bot.event
async def on_ready():
    global http_session
    if http_session is None or http_session.closed:
        http_session = aiohttp.ClientSession(headers=_MEME_HEADERS)
    logger.info(
        "%s online | v%s | prefix=%s | ai_cd=%ss | light_cd=%ss | tree_synced=%s",
        bot.user,
        __version__,
        COMMAND_PREFIX,
        AI_COOLDOWN,
        LIGHT_COOLDOWN,
        _tree_synced,
    )
    if STATUS_ROTATION and not change_status.is_running():
        change_status.start()


@bot.event
async def on_command_error(ctx, error):
    err = getattr(error, "original", error)
    if isinstance(error, commands.CommandOnCooldown):
        msg = f"Slow down — wait **{error.retry_after:.1f}s**."
        if ctx.interaction and not ctx.interaction.response.is_done():
            await ctx.interaction.response.send_message(msg, ephemeral=True)
        else:
            await ctx.send(msg, delete_after=8)
    elif isinstance(error, commands.CommandNotFound):
        await ctx.send(f"Unknown. Try `{COMMAND_PREFIX}help` or `/help`.", delete_after=10)
    elif isinstance(error, commands.MissingRequiredArgument):
        await ctx.send(f"Missing arg. See `{COMMAND_PREFIX}help`.", delete_after=10)
    elif isinstance(error, commands.BadArgument):
        await ctx.send(f"Bad argument. See `{COMMAND_PREFIX}help`.", delete_after=10)
    else:
        _bump(error=True)
        logger.error("Command error: %s", sanitize_log_text(str(err)))
        await ctx.send(f"Error: `{type(err).__name__}` — try again or `{COMMAND_PREFIX}help`.")


@bot.event
async def on_message(message: discord.Message):
    if message.author.bot:
        return

    if bot.user and bot.user.mentioned_in(message) and not message.content.startswith(COMMAND_PREFIX):
        # Lightweight fake ctx for access checks
        class _M:
            pass

        mctx = _M()
        mctx.guild = message.guild
        mctx.author = message.author
        mctx.channel = message.channel
        mctx.interaction = None
        mctx.send = message.channel.send

        if not await check_ai_access(mctx):
            await bot.process_commands(message)
            return

        uid = message.author.id
        now = time.time()
        _mention_cd.purge_expired(now)
        until = _mention_cd.get_expiry(uid)
        if until > now:
            await message.channel.send(
                f"Wait **{until - now:.0f}s** before @mentioning me again.", delete_after=6
            )
        else:
            _mention_cd.set(uid, now + AI_COOLDOWN)
            prompt = (
                message.content.replace(f"<@{bot.user.id}>", "")
                .replace(f"<@!{bot.user.id}>", "")
                .strip()
                or "Short sarcastic greeting (1-2 sentences)."
            )
            _bump(cmd="mention")
            async with message.channel.typing():
                try:
                    r = await with_ai_slot(
                        get_ai_response(prompt, max_output_tokens=MAX_TOKENS_SHORT)
                    )
                    await send_ai_reply(message.channel, r)
                except Exception as e:
                    logger.error("Mention: %s", sanitize_log_text(str(e)))
                    await message.channel.send(_friendly_ai_error(e))

    await bot.process_commands(message)


async def _read_attachment(att: discord.Attachment) -> Optional[dict]:
    if att.size and att.size > MAX_ATTACH_BYTES:
        return None
    mime = att.content_type or "application/octet-stream"
    if not is_allowed_image_mime(mime):
        return {"error": "mime"}
    data = await att.read()
    return {"bytes": data, "mime_type": mime.split(";")[0].strip()}


# ---------- Hybrid commands ----------
@bot.hybrid_command(name="help", description="List bot commands")
@_light_cd
async def help_cmd(ctx):
    _bump(cmd="help")
    p = COMMAND_PREFIX
    emb = _brand_embed(
        "Commands",
        f"Prefix `{p}` or slash `/` · AI cooldown **{AI_COOLDOWN}s** · light **{LIGHT_COOLDOWN}s**",
    )
    emb.add_field(
        name="AI",
        value=(
            f"`{p}ask <text>` — ask AI (reply/attach image ok)\n"
            f"`{p}roast [@user]` — light roast (if enabled)\n"
            f"`{p}summarize [n]` — chat summary (Manage Messages)\n"
            f"`{p}choose A | B` — pick one\n"
            f"@bot text — short ask"
        ),
        inline=False,
    )
    emb.add_field(
        name="Fun / util",
        value=(
            f"`{p}meme` · `{p}dankmeme` · `{p}funfact`\n"
            f"`{p}ping` · `{p}info` · `{p}usage` · `{p}privacy` · `{p}help`"
        ),
        inline=False,
    )
    emb.add_field(
        name="Privacy",
        value="AI replies use third-party providers (Gemini / Groq / OpenRouter). See `/privacy`.",
        inline=False,
    )
    await ctx.send(embed=emb)


@bot.hybrid_command(name="privacy", description="How this bot handles data")
@_light_cd
async def privacy_cmd(ctx):
    _bump(cmd="privacy")
    emb = _brand_embed(
        "Privacy notice",
        "This bot may send your prompts, optional image attachments, and (for summarize) "
        "recent channel messages to **third-party AI APIs**: Google Gemini, Groq, and/or OpenRouter. "
        "Memes are fetched from **meme-api.com**. "
        "No chat is stored on disk by the bot (in-memory counters only, reset on restart). "
        "Do not share secrets or personal data you would not send to those providers. "
        "Server admins can restrict guilds/roles and require Manage Messages for summarize.",
    )
    await ctx.send(embed=emb)


@bot.hybrid_command(name="ask", description="Ask the AI (token-efficient)")
@app_commands.describe(prompt="Your question or prompt", image="Optional image attachment (slash)")
@_ai_cd
async def ask(
    ctx,
    *,
    prompt: Optional[str] = None,
    image: Optional[discord.Attachment] = None,
):
    _bump(cmd="ask")
    if not await check_ai_access(ctx):
        return

    # Defer slash early (before slow I/O)
    if ctx.interaction and not ctx.interaction.response.is_done():
        await ctx.defer()

    if getattr(ctx, "message", None) and ctx.message.reference:
        try:
            replied = await ctx.channel.fetch_message(ctx.message.reference.message_id)
            rt = truncate(replied.content or "", 1500)
            prompt = f"Context: {rt}\n\nQuestion: {prompt}" if prompt else rt
        except Exception:
            await ctx.send("Couldn't read the replied message.")
            return

    attachment = None
    candidates: list[discord.Attachment] = []
    if image is not None:
        candidates.append(image)
    if getattr(ctx, "message", None) and ctx.message.attachments:
        candidates.extend(ctx.message.attachments)

    if candidates:
        att = candidates[0]
        if att.size and att.size > MAX_ATTACH_BYTES:
            await ctx.send(f"File too large (max ~{MAX_ATTACH_BYTES // (1024 * 1024)}MB).")
            return
        parsed = await _read_attachment(att)
        if parsed is None:
            await ctx.send(f"File too large (max ~{MAX_ATTACH_BYTES // (1024 * 1024)}MB).")
            return
        if parsed.get("error") == "mime":
            await ctx.send("Only image attachments are allowed (jpeg/png/gif/webp).")
            return
        attachment = parsed
        prompt = prompt or "Briefly describe this image."

    if not prompt and not attachment:
        await ctx.send(f"Usage: `{COMMAND_PREFIX}ask <prompt>` or `/ask prompt:...` (+ optional image)")
        return

    async with ctx.typing():
        try:
            r = await with_ai_slot(
                get_ai_response(
                    prompt or "Describe the image briefly.",
                    attachment,
                    MAX_TOKENS_DEFAULT,
                )
            )
            await send_ai_reply(ctx, r)
        except Exception as e:
            logger.error("ask: %s", sanitize_log_text(str(e)))
            await ctx.send(_friendly_ai_error(e))


@bot.hybrid_command(name="roast", description="Light playful roast")
@app_commands.describe(member="Who to roast (default: you)")
@_ai_cd
async def roast(ctx, member: Optional[discord.Member] = None):
    _bump(cmd="roast")
    if not ROAST_ENABLED:
        await ctx.send("Roast is disabled on this bot.")
        return
    if not await check_ai_access(ctx):
        return
    member = member or (ctx.author if isinstance(ctx.author, discord.Member) else None)
    if member is None:
        await ctx.send("Could not resolve target member.")
        return
    if member.bot:
        await ctx.send("I don't roast bots.")
        return
    if member.id != ctx.author.id and ROAST_OTHERS_REQUIRE_MANAGE:
        m = ctx.author if isinstance(ctx.author, discord.Member) else None
        if not _member_has_manage_messages(m):
            await ctx.send("Roasting others requires **Manage Messages** (or roast yourself).")
            return
    if ctx.interaction and not ctx.interaction.response.is_done():
        await ctx.defer()
    prompt = (
        f"One witty playful roast of '{member.display_name}'. Under 200 chars. "
        "No slurs, no protected-class attacks, no sexual content, no real harm. No preamble."
    )
    async with ctx.typing():
        try:
            await send_ai_reply(
                ctx,
                await with_ai_slot(get_ai_response(prompt, max_output_tokens=MAX_TOKENS_ROAST)),
            )
        except Exception as e:
            await ctx.send(_friendly_ai_error(e))


@bot.hybrid_command(name="summarize", description="Summarize recent chat (privacy-gated)")
@app_commands.describe(limit="How many messages to scan (3-25)")
@_ai_cd
async def summarize(ctx, limit: int = 15):
    _bump(cmd="summarize")
    if not await check_ai_access(ctx, need_manage_for_summarize=True):
        return
    limit = max(3, min(int(limit), MAX_SUMMARIZE_LIMIT))
    if ctx.interaction and not ctx.interaction.response.is_done():
        await ctx.defer()
    async with ctx.typing():
        try:
            pairs: list[tuple[str, str]] = []
            async for msg in ctx.channel.history(limit=limit + 1):
                if msg.author.bot or (getattr(ctx, "message", None) and msg.id == ctx.message.id):
                    continue
                c = (msg.content or "").strip()
                if not c:
                    continue
                if len(c) > MAX_HISTORY_MSG_CHARS:
                    c = c[: MAX_HISTORY_MSG_CHARS - 3] + "..."
                pairs.append((msg.author.display_name, c))
            if not pairs:
                await ctx.send("Nothing to summarize.")
                return
            if SUMMARIZE_ANONYMIZE:
                lines = anonymize_lines(list(reversed(pairs)))
            else:
                lines = [f"{n}: {t}" for n, t in reversed(pairs)]
            prompt = (
                "Summarize in 2 witty, light bullets. No slurs. Be brief. "
                "Names may be anonymized.\n\n" + "\n".join(lines)
            )
            await send_ai_reply(
                ctx,
                await with_ai_slot(get_ai_response(prompt, max_output_tokens=MAX_TOKENS_SHORT)),
            )
        except Exception as e:
            await ctx.send(_friendly_ai_error(e))


@bot.hybrid_command(name="choose", description="Pick one option (use | between choices)")
@app_commands.describe(choices="e.g. pizza | burgers | tacos")
@_ai_cd
async def choose(ctx, *, choices: str):
    _bump(cmd="choose")
    if not await check_ai_access(ctx):
        return
    opts = [o.strip()[:120] for o in choices.split("|") if o.strip()][:12]
    if len(opts) < 2:
        await ctx.send(f"Need 2+ options: `{COMMAND_PREFIX}choose A | B`")
        return
    if ctx.interaction and not ctx.interaction.response.is_done():
        await ctx.defer()
    prompt = f"Pick exactly one: {opts}. One short playful sarcastic sentence why. No preamble."
    async with ctx.typing():
        try:
            await send_ai_reply(
                ctx,
                await with_ai_slot(get_ai_response(prompt, max_output_tokens=MAX_TOKENS_SHORT)),
            )
        except Exception as e:
            await ctx.send(_friendly_ai_error(e))


@bot.hybrid_command(name="meme", description="Random meme")
@_light_cd
async def meme(ctx):
    _bump(cmd="meme")
    if ctx.guild and not _guild_allowed(ctx.guild):
        await _deny(ctx, "This bot is not enabled here.")
        return
    if ctx.interaction and not ctx.interaction.response.is_done():
        await ctx.defer()
    await _send_meme(ctx, title="Meme")


@bot.hybrid_command(name="dankmeme", description="Dank meme")
@_light_cd
async def dankmeme(ctx):
    _bump(cmd="dankmeme")
    if ctx.guild and not _guild_allowed(ctx.guild):
        await _deny(ctx, "This bot is not enabled here.")
        return
    if ctx.interaction and not ctx.interaction.response.is_done():
        await ctx.defer()
    ch = ctx.channel
    if getattr(ch, "is_nsfw", None) and not ch.is_nsfw():
        await ctx.send("For safer servers, use `/meme` in SFW channels. Dank feed may be edgy.")
    await _send_meme(ctx, "dankmemes", "Dank", discord.Color.dark_purple())


@bot.hybrid_command(name="ping", description="Bot latency")
@_light_cd
async def ping(ctx):
    _bump(cmd="ping")
    await ctx.send(f"Pong · `{round(bot.latency * 1000)}ms` · v{__version__}")


@bot.hybrid_command(name="funfact", description="Random fun fact (AI not involved)")
@_light_cd
async def funfact(ctx):
    _bump(cmd="funfact")
    try:
        await ctx.send(f"🧠 {randfacts.get_fact(True)}")
    except Exception:
        await ctx.send("Fact machine blanked. Retry.")


@bot.hybrid_command(name="info", description="Providers & status (ops)")
@_light_cd
async def info(ctx):
    _bump(cmd="info")
    member = ctx.author if isinstance(ctx.author, discord.Member) else None
    is_ops = _ops_ok(member, ctx.author)
    emb = _brand_embed("Bot info", color=discord.Color.blue())
    emb.add_field(name="Version", value=__version__, inline=True)
    emb.add_field(name="Prefix", value=COMMAND_PREFIX, inline=True)
    emb.add_field(name="AI cooldown", value=f"{AI_COOLDOWN}s", inline=True)
    emb.add_field(
        name="Budgets",
        value=f"global×{GLOBAL_AI_CONCURRENCY} · guild/{GUILD_AI_PER_MINUTE}/min · user/{USER_AI_PER_MINUTE}/min",
        inline=False,
    )
    if is_ops:
        emb.add_field(
            name="Last AI",
            value=f"{last_provider}"
            + (f" · {last_provider_detail}" if last_provider_detail else ""),
            inline=True,
        )
        for name, pool, model, extra in (
            ("Gemini", gemini_pool, GEMINI_MODEL, f"think={THINKING_LEVEL}"),
            ("Groq", groq_pool, GROQ_MODEL, "fallback"),
            ("OpenRouter", openrouter_pool, OPENROUTER_MODEL, "fallback"),
        ):
            if pool.enabled:
                emb.add_field(
                    name=name,
                    value=f"`{model}`\n{pool.available_count()}/{pool.size} keys\n{extra}",
                    inline=True,
                )
            else:
                emb.add_field(name=name, value="off", inline=True)
        emb.add_field(name="Tree synced", value=str(_tree_synced), inline=True)
    else:
        emb.add_field(
            name="Providers",
            value="Gemini → Groq → OpenRouter (details: admins only)",
            inline=False,
        )
        emb.add_field(name="Last AI", value=last_provider if last_provider else "none", inline=True)
    await ctx.send(embed=emb)


@bot.hybrid_command(name="usage", description="In-memory usage (ops)")
@_light_cd
async def usage(ctx):
    _bump(cmd="usage")
    member = ctx.author if isinstance(ctx.author, discord.Member) else None
    if not _ops_ok(member, ctx.author):
        await _deny(ctx, "Usage stats are limited to server admins.")
        return
    up = int(time.time() - _usage["started"])
    h, m, s = up // 3600, (up % 3600) // 60, up % 60
    top = sorted(_usage["cmds"].items(), key=lambda x: -x[1])[:8]
    cmds = ", ".join(f"{k}:{v}" for k, v in top) or "none"
    emb = _brand_embed(
        "Usage (RAM only · resets on restart)",
        f"Uptime `{h}h{m}m{s}s`",
        color=discord.Color.green(),
    )
    emb.add_field(
        name="AI calls",
        value=(
            f"total **{_usage['ai']}**\n"
            f"gemini `{_usage['gemini']}` · groq `{_usage['groq']}` · or `{_usage['openrouter']}`\n"
            f"errors `{_usage['errors']}`\n"
            f"tokens in/out `{_usage['tokens_in']}` / `{_usage['tokens_out']}` (best-effort)"
        ),
        inline=False,
    )
    emb.add_field(name="Commands", value=cmds[:1000], inline=False)
    await ctx.send(embed=emb)


def main() -> None:
    global gemini_pool, groq_pool, openrouter_pool
    if not DISCORD_TOKEN:
        raise SystemExit("DISCORD_TOKEN is required")
    gemini_pool, groq_pool, openrouter_pool = _build_pools()
    if not (gemini_pool.enabled or groq_pool.enabled or openrouter_pool.enabled):
        raise SystemExit("Need GEMINI_API_KEY and/or GROQ_API_KEY and/or OPENROUTER_API_KEY")
    try:
        bot.run(DISCORD_TOKEN)
    except discord.errors.PrivilegedIntentsRequired:
        raise SystemExit(
            "\n"
            "Discord Privileged Intent required: MESSAGE CONTENT\n"
            "This bot needs it for prefix commands (!ask) and @mentions.\n\n"
            "Fix (Developer Portal):\n"
            "  1. Open https://discord.com/developers/applications\n"
            "  2. Select your bot application\n"
            "  3. Left sidebar → Bot\n"
            "  4. Scroll to Privileged Gateway Intents\n"
            "  5. Enable: MESSAGE CONTENT INTENT\n"
            "  6. Save changes\n"
            "  7. Re-run: python main.py\n\n"
            "Optional (not required by this bot):\n"
            "  - SERVER MEMBERS INTENT — leave off unless you add member features\n"
            "  - PRESENCE INTENT — leave off\n"
            "Voice warnings (PyNaCl / davey) are safe to ignore if you do not use voice.\n"
        ) from None


if __name__ == "__main__":
    main()
