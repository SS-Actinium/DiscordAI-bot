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

load_dotenv()
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# --- Config (env) ---
SASSY_PROMPT = (
    "You are a highly intelligent, deeply sarcastic,Women, sassy AI. "
    "Answer accurately but wrap replies in witty, playfully mocking remarks. Be concise."
)
DISCORD_TOKEN = os.getenv("DISCORD_TOKEN")
COMMAND_PREFIX = os.getenv("COMMAND_PREFIX", "!")
CMD_COOLDOWN = int(os.getenv("CMD_COOLDOWN_SECONDS", "10"))

GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash")
THINKING_LEVEL = os.getenv("GEMINI_THINKING_LEVEL", "minimal").lower()
GROQ_MODEL = os.getenv("GROQ_MODEL", "llama-3.1-8b-instant")
OPENROUTER_MODEL = os.getenv("OPENROUTER_MODEL", "meta-llama/llama-3.3-70b-instruct:free")
OPENROUTER_SITE_URL = os.getenv("OPENROUTER_SITE_URL", "")
OPENROUTER_APP_NAME = os.getenv("OPENROUTER_APP_NAME", "Discord AI Bot")
KEY_COOLDOWN_SECONDS = int(
    os.getenv("KEY_COOLDOWN_SECONDS", os.getenv("GEMINI_KEY_COOLDOWN_SECONDS", "300"))
)

MAX_TOKENS_DEFAULT = int(os.getenv("MAX_TOKENS_DEFAULT", "512"))
MAX_TOKENS_SHORT = int(os.getenv("MAX_TOKENS_SHORT", "256"))
MAX_TOKENS_ROAST = int(os.getenv("MAX_TOKENS_ROAST", "150"))
MAX_PROMPT_CHARS = int(os.getenv("MAX_PROMPT_CHARS", "4000"))
MAX_HISTORY_MSG_CHARS = 200
MAX_SUMMARIZE_LIMIT = 25
DISCORD_MSG_LIMIT = 2000

_KEY_EXHAUSTED_MARKERS = (
    "429", "resource_exhausted", "resource exhausted", "quota", "rate limit",
    "rate_limit", "ratelimit", "too many requests", "exceeded", "billing",
    "permission_denied", "api key not valid", "invalid api key", "api_key_invalid",
    "unauthenticated", "insufficient_quota", "401", "403", "502", "503",
    "overloaded", "capacity",
)

# Tiny in-memory usage stats (no disk I/O)
_usage = {
    "ai": 0,
    "gemini": 0,
    "groq": 0,
    "openrouter": 0,
    "cmds": {},  # name -> count
    "errors": 0,
    "started": time.time(),
}
# Mention cooldown: user_id -> expiry (capped size)
_mention_cd: dict[int, float] = {}
_MENTION_CD_MAX = 256

last_provider = "none"
last_provider_detail = ""


def _collect_keys(*env_names: str, numbered_prefix: Optional[str] = None) -> list[str]:
    keys: list[str] = []
    for name in env_names:
        raw = os.getenv(name, "")
        if not raw:
            continue
        for part in raw.replace(";", ",").split(","):
            k = part.strip()
            if k:
                keys.append(k)
    if numbered_prefix:
        for i in range(2, 21):
            k = os.getenv(f"{numbered_prefix}_{i}", "").strip()
            if k:
                keys.append(k)
    out, seen = [], set()
    for k in keys:
        if k not in seen:
            seen.add(k)
            out.append(k)
    return out


def _mask_key(key: str) -> str:
    return "****" if len(key) <= 8 else f"{key[:4]}...{key[-4:]}"


def _bump(cmd: str = "", provider: str = "", error: bool = False) -> None:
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


def _is_key_exhausted_error(exc: BaseException) -> bool:
    msg = str(exc).lower()
    code = getattr(exc, "code", None) or getattr(exc, "status_code", None)
    if code in (401, 403, 429, 502, 503):
        return True
    status = getattr(exc, "status", None)
    if status in ("RESOURCE_EXHAUSTED", "PERMISSION_DENIED", "UNAUTHENTICATED", "UNAVAILABLE"):
        return True
    resp = getattr(exc, "response", None)
    if resp is not None and getattr(resp, "status_code", None) in (401, 403, 429, 502, 503):
        return True
    return any(m in msg for m in _KEY_EXHAUSTED_MARKERS)


def _is_thinking_config_error(exc: BaseException) -> bool:
    msg = str(exc).lower()
    return "thinking" in msg and any(
        x in msg for x in ("thinking_level", "thinking_config", "thinking_budget", "invalid", "unsupported", "unknown")
    )


def _friendly_ai_error(exc: BaseException) -> str:
    """Short user-facing AI failure text (no stack dumps)."""
    msg = str(exc).lower()
    ready = []
    if gemini_pool.enabled:
        ready.append(f"Gemini {gemini_pool.available_count()}/{gemini_pool.size}")
    if groq_pool.enabled:
        ready.append(f"Groq {groq_pool.available_count()}/{groq_pool.size}")
    if openrouter_pool.enabled:
        ready.append(f"OpenRouter {openrouter_pool.available_count()}/{openrouter_pool.size}")
    keys = ", ".join(ready) if ready else "no keys"
    if any(x in msg for x in ("429", "quota", "rate", "exhausted", "resource_exhausted")):
        return f"AI rate-limited / quota hit. Keys ready: {keys}. Wait ~{KEY_COOLDOWN_SECONDS // 60 or 1}m and retry."
    if any(x in msg for x in ("401", "403", "invalid api", "unauthenticated", "permission")):
        return f"AI auth failed (bad/expired key). Keys ready: {keys}. Check `.env`."
    if "all" in msg and "fail" in msg:
        return f"All AI providers failed. Keys ready: {keys}. Try again later."
    return f"AI error. Keys ready: {keys}. Try again shortly."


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
        return f"#{self._index + 1} ({_mask_key(self.keys[self._index])})"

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

    def rotate_after_failure(self, failed_index: int) -> None:
        self.mark_exhausted(failed_index)
        nxt = self._next_available(failed_index + 1)
        if nxt is not None:
            self._index = nxt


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
                AsyncOpenAI(api_key=k, base_url=base_url, default_headers=default_headers or None, timeout=60.0)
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
        return f"#{self._index + 1} ({_mask_key(self.keys[self._index])})"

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

    def rotate_after_failure(self, failed_index: int) -> None:
        self.mark_exhausted(failed_index)
        nxt = self._next_available(failed_index + 1)
        if nxt is not None:
            self._index = nxt


if not DISCORD_TOKEN:
    raise ValueError("DISCORD_TOKEN is required")

GEMINI_KEYS = _collect_keys("GEMINI_API_KEY", "GEMINI_API_KEYS", numbered_prefix="GEMINI_API_KEY")
GROQ_KEYS = _collect_keys("GROQ_API_KEY", "GROQ_API_KEYS", numbered_prefix="GROQ_API_KEY")
OPENROUTER_KEYS = _collect_keys(
    "OPENROUTER_API_KEY", "OPENROUTER_API_KEYS", numbered_prefix="OPENROUTER_API_KEY"
)
if not (GEMINI_KEYS or GROQ_KEYS or OPENROUTER_KEYS):
    raise ValueError("Need GEMINI_API_KEY and/or GROQ_API_KEY and/or OPENROUTER_API_KEY")

gemini_pool = GeminiKeyPool(GEMINI_KEYS, GEMINI_MODEL, KEY_COOLDOWN_SECONDS)
groq_pool = OpenAICompatPool("groq", GROQ_KEYS, "https://api.groq.com/openai/v1", GROQ_MODEL, KEY_COOLDOWN_SECONDS)
_or_h = {}
if OPENROUTER_SITE_URL:
    _or_h["HTTP-Referer"] = OPENROUTER_SITE_URL
if OPENROUTER_APP_NAME:
    _or_h["X-Title"] = OPENROUTER_APP_NAME
openrouter_pool = OpenAICompatPool(
    "openrouter", OPENROUTER_KEYS, "https://openrouter.ai/api/v1", OPENROUTER_MODEL,
    KEY_COOLDOWN_SECONDS, _or_h or None,
)

intents = discord.Intents.default()
intents.message_content = True
bot = commands.Bot(command_prefix=COMMAND_PREFIX, intents=intents, help_command=None)
http_session: Optional[aiohttp.ClientSession] = None
_tree_synced = False

_STATUSES = (
    discord.Game("judging your choices"),
    discord.Activity(type=discord.ActivityType.listening, name="your excuses"),
    discord.Activity(type=discord.ActivityType.watching, name="humans fail"),
)

# Shared cooldown for hybrid commands
_cd = commands.cooldown(1, CMD_COOLDOWN, commands.BucketType.user)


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


def _truncate(text: str, limit: int = MAX_PROMPT_CHARS) -> str:
    if not text or len(text) <= limit:
        return text or ""
    return text[: limit - 20].rstrip() + "\n...[truncated]"


def _split_discord(text: str) -> list[str]:
    if len(text) <= DISCORD_MSG_LIMIT:
        return [text]
    return [text[i : i + DISCORD_MSG_LIMIT] for i in range(0, len(text), DISCORD_MSG_LIMIT)]


def _set_last_provider(name: str, detail: str = "") -> None:
    global last_provider, last_provider_detail
    last_provider, last_provider_detail = name, detail
    _bump(provider=name)


async def _gemini_once(client, contents, max_out: int) -> str:
    try:
        r = await client.aio.models.generate_content(
            model=GEMINI_MODEL, contents=contents, config=_gen_config(max_out)
        )
    except Exception as e:
        if not _is_thinking_config_error(e):
            raise
        r = await client.aio.models.generate_content(
            model=GEMINI_MODEL, contents=contents, config=_gen_config(max_out, budget0=True)
        )
    text = (r.text or "").strip()
    if not text:
        raise ValueError("Empty Gemini response")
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
            logger.warning("Gemini key fail: %s", e)
            gemini_pool.rotate_after_failure(idx)
    raise RuntimeError(f"All Gemini keys failed: {last_err}") from last_err


def _openai_user_content(prompt: str, attachment: Optional[dict]):
    if not attachment:
        return prompt
    mime = (attachment.get("mime_type") or "").lower()
    if mime.startswith("image/"):
        b64 = base64.b64encode(attachment["bytes"]).decode("ascii")
        return [
            {"type": "text", "text": prompt},
            {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}},
        ]
    return f"{prompt}\n\n[Attachment: {mime or 'file'}; respond from prompt alone if unseen.]"


async def _try_openai_pool(pool: OpenAICompatPool, prompt: str, attachment: Optional[dict], max_out: int) -> str:
    if not pool.enabled:
        raise RuntimeError(f"{pool.name} not configured")
    messages = [
        {"role": "system", "content": SASSY_PROMPT},
        {"role": "user", "content": _openai_user_content(prompt, attachment)},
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
                model=pool.model, messages=messages, max_tokens=max_out, temperature=0.9
            )
            text = (resp.choices[0].message.content or "").strip()
            if not text:
                raise ValueError(f"Empty {pool.name} response")
            _set_last_provider(pool.name, pool.active_label())
            return text
        except Exception as e:
            last_err = e
            logger.warning("%s fail: %s", pool.name, e)
            pool.rotate_after_failure(idx)
    raise RuntimeError(f"All {pool.name} keys failed: {last_err}") from last_err


async def get_ai_response(
    prompt: str,
    attachment_data: Optional[dict] = None,
    max_output_tokens: int = MAX_TOKENS_DEFAULT,
) -> str:
    prompt = _truncate(prompt)
    errors = []
    if gemini_pool.enabled:
        try:
            return await _try_gemini(prompt, attachment_data, max_output_tokens)
        except Exception as e:
            logger.warning("Gemini failed → fallback: %s", e)
            errors.append(f"gemini: {e}")
    if groq_pool.enabled:
        try:
            return await _try_openai_pool(groq_pool, prompt, attachment_data, max_output_tokens)
        except Exception as e:
            logger.warning("Groq failed → fallback: %s", e)
            errors.append(f"groq: {e}")
    if openrouter_pool.enabled:
        try:
            return await _try_openai_pool(openrouter_pool, prompt, attachment_data, max_output_tokens)
        except Exception as e:
            errors.append(f"openrouter: {e}")
    _bump(error=True)
    raise RuntimeError("All AI providers failed. " + " | ".join(errors) if errors else "No providers.")


async def send_ai_reply(dest, text: str) -> None:
    for chunk in _split_discord(text):
        await dest.send(chunk)


async def _reply(ctx, text: str) -> None:
    """Works for prefix and slash (hybrid) contexts."""
    if getattr(ctx, "interaction", None) and not ctx.interaction.response.is_done():
        # hybrid may already defer
        pass
    for chunk in _split_discord(text):
        await ctx.send(chunk)


# ---------- Meme helpers ----------
_IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".gif", ".webp")
_MEME_HEADERS = {"User-Agent": "DiscordMemeBot/1.0", "Accept": "application/json"}


def _pick_meme_image(data: dict) -> Optional[str]:
    url = data.get("url") or ""
    if url and url.split("?")[0].lower().endswith(_IMAGE_EXTS):
        return url
    for p in data.get("preview") or []:
        if isinstance(p, str) and p.split("?")[0].lower().endswith(_IMAGE_EXTS):
            return p
    return None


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
                async with session.get(base, headers=_MEME_HEADERS, timeout=aiohttp.ClientTimeout(total=10)) as resp:
                    if resp.status != 200:
                        last_err = RuntimeError(f"HTTP {resp.status}")
                        continue
                    data = await resp.json(content_type=None)
            except Exception as e:
                last_err = e
                continue
            if data.get("nsfw"):
                continue
            img = _pick_meme_image(data)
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
    try:
        data = await _fetch_meme(subreddit)
        emb = discord.Embed(
            title=(data.get("title") or title)[:256],
            url=data.get("postLink"),
            color=color or discord.Color.random(),
        )
        emb.set_image(url=data["url"])
        emb.set_footer(text=f"r/{data.get('subreddit', subreddit or '?')}")
        await ctx.send(embed=emb)
    except discord.Forbidden:
        await ctx.send("Need **Embed Links** + **Send Messages** permission.")
    except Exception as e:
        logger.error("Meme: %s", e)
        await ctx.send(f"Meme fetch failed (`{type(e).__name__}`). Try again.")


# ---------- Lifecycle ----------
@tasks.loop(minutes=30)
async def change_status():
    await bot.change_presence(activity=random.choice(_STATUSES))


@bot.event
async def on_ready():
    global http_session, _tree_synced
    if http_session is None or http_session.closed:
        http_session = aiohttp.ClientSession(headers=_MEME_HEADERS)
    logger.info("%s online | prefix=%s | cooldown=%ss", bot.user, COMMAND_PREFIX, CMD_COOLDOWN)
    if not _tree_synced:
        try:
            synced = await bot.tree.sync()
            logger.info("Slash commands synced: %d", len(synced))
        except Exception as e:
            logger.error("Slash sync failed: %s", e)
        _tree_synced = True
    if not change_status.is_running():
        change_status.start()


_original_close = bot.close


async def _close():
    global http_session
    if http_session and not http_session.closed:
        await http_session.close()
        http_session = None
    await _original_close()


bot.close = _close


@bot.event
async def on_command_error(ctx, error):
    err = getattr(error, "original", error)
    if isinstance(error, commands.CommandOnCooldown):
        await ctx.send(f"Slow down — wait **{error.retry_after:.1f}s** (cooldown {CMD_COOLDOWN}s).", delete_after=8)
    elif isinstance(error, commands.CommandNotFound):
        await ctx.send(f"Unknown. Try `{COMMAND_PREFIX}help` or `/help`.", delete_after=10)
    elif isinstance(error, commands.MissingRequiredArgument):
        await ctx.send(f"Missing arg. See `{COMMAND_PREFIX}help`.", delete_after=10)
    elif isinstance(error, commands.BadArgument):
        await ctx.send(f"Bad argument. See `{COMMAND_PREFIX}help`.", delete_after=10)
    else:
        _bump(error=True)
        logger.error("Command error: %s", err)
        await ctx.send(f"Error: `{type(err).__name__}` — try again or `{COMMAND_PREFIX}help`.")


@bot.event
async def on_message(message):
    if message.author.bot:
        await bot.process_commands(message)
        return

    # @mention → short AI (separate light cooldown)
    if bot.user and bot.user.mentioned_in(message) and not message.content.startswith(COMMAND_PREFIX):
        uid = message.author.id
        now = time.time()
        until = _mention_cd.get(uid, 0)
        if until > now:
            await message.channel.send(f"Wait **{until - now:.0f}s** before @mentioning me again.", delete_after=6)
        else:
            if len(_mention_cd) >= _MENTION_CD_MAX:
                _mention_cd.clear()
            _mention_cd[uid] = now + CMD_COOLDOWN
            prompt = (
                message.content.replace(f"<@{bot.user.id}>", "")
                .replace(f"<@!{bot.user.id}>", "")
                .strip()
                or "Short sarcastic greeting (1-2 sentences)."
            )
            _bump(cmd="mention")
            async with message.channel.typing():
                try:
                    r = await get_ai_response(prompt, max_output_tokens=MAX_TOKENS_SHORT)
                    await send_ai_reply(message.channel, r)
                except Exception as e:
                    logger.error("Mention: %s", e)
                    await message.channel.send(_friendly_ai_error(e))

    await bot.process_commands(message)


# ---------- Hybrid commands (prefix + slash) ----------
def _cd_deco(fn):
    return commands.cooldown(1, CMD_COOLDOWN, commands.BucketType.user)(fn)


@bot.hybrid_command(name="help", description="List bot commands")
@_cd_deco
async def help_cmd(ctx):
    _bump(cmd="help")
    p = COMMAND_PREFIX
    emb = discord.Embed(
        title="Commands",
        description=f"Prefix `{p}` or slash `/` · cooldown **{CMD_COOLDOWN}s**/user",
        color=discord.Color.blurple(),
    )
    emb.add_field(
        name="AI",
        value=(
            f"`{p}ask <text>` — ask AI (reply/attach ok)\n"
            f"`{p}roast [@user]` — short roast\n"
            f"`{p}summarize [n]` — chat summary\n"
            f"`{p}choose A | B` — pick one\n"
            f"@bot text — short ask"
        ),
        inline=False,
    )
    emb.add_field(
        name="Fun / util",
        value=(
            f"`{p}meme` · `{p}dankmeme` · `{p}funfact`\n"
            f"`{p}ping` · `{p}info` · `{p}usage` · `{p}help`"
        ),
        inline=False,
    )
    emb.set_footer(text="Made by snatching water from childrens of africa.")
    await ctx.send(embed=emb)


@bot.hybrid_command(name="ask", description="Ask the AI (short, token-efficient)")
@app_commands.describe(prompt="Your question or prompt")
@_cd_deco
async def ask(ctx, *, prompt: str = None):
    _bump(cmd="ask")
    # Reply context (prefix only — slash has no message reference the same way)
    if getattr(ctx, "message", None) and ctx.message.reference:
        try:
            replied = await ctx.channel.fetch_message(ctx.message.reference.message_id)
            rt = _truncate(replied.content or "", 1500)
            prompt = f"Context: {rt}\n\nQuestion: {prompt}" if prompt else rt
        except Exception:
            await ctx.send("Couldn't read the replied message.")
            return

    attachment = None
    if getattr(ctx, "message", None) and ctx.message.attachments:
        att = ctx.message.attachments[0]
        if att.size and att.size > 4 * 1024 * 1024:
            await ctx.send("File too large (max ~4MB).")
            return
        attachment = {
            "bytes": await att.read(),
            "mime_type": att.content_type or "application/octet-stream",
        }
        prompt = prompt or "Briefly describe this attachment."

    if not prompt and not attachment:
        await ctx.send(f"Usage: `{COMMAND_PREFIX}ask <prompt>` or `/ask prompt:...`")
        return

    # Defer slash so Discord doesn't timeout during AI
    if ctx.interaction and not ctx.interaction.response.is_done():
        await ctx.defer()

    async with ctx.typing():
        try:
            r = await get_ai_response(
                prompt or "Describe the attachment briefly.",
                attachment,
                MAX_TOKENS_DEFAULT,
            )
            await send_ai_reply(ctx, r)
        except Exception as e:
            logger.error("ask: %s", e)
            await ctx.send(_friendly_ai_error(e))


@bot.hybrid_command(name="roast", description="Roast a user")
@app_commands.describe(member="Who to roast (default: you)")
@_cd_deco
async def roast(ctx, member: Optional[discord.Member] = None):
    _bump(cmd="roast")
    member = member or ctx.author
    if ctx.interaction and not ctx.interaction.response.is_done():
        await ctx.defer()
    prompt = f"One witty sarcastic roast of '{member.display_name}'. Under 200 chars. No preamble."
    async with ctx.typing():
        try:
            await send_ai_reply(ctx, await get_ai_response(prompt, max_output_tokens=MAX_TOKENS_ROAST))
        except Exception as e:
            await ctx.send(_friendly_ai_error(e))


@bot.hybrid_command(name="summarize", description="Summarize recent chat")
@app_commands.describe(limit="How many messages to scan (3-25)")
@_cd_deco
async def summarize(ctx, limit: int = 15):
    _bump(cmd="summarize")
    limit = max(3, min(int(limit), MAX_SUMMARIZE_LIMIT))
    if ctx.interaction and not ctx.interaction.response.is_done():
        await ctx.defer()
    async with ctx.typing():
        try:
            lines = []
            async for msg in ctx.channel.history(limit=limit + 1):
                if msg.author.bot or (getattr(ctx, "message", None) and msg.id == ctx.message.id):
                    continue
                c = (msg.content or "").strip()
                if not c:
                    continue
                if len(c) > MAX_HISTORY_MSG_CHARS:
                    c = c[: MAX_HISTORY_MSG_CHARS - 3] + "..."
                lines.append(f"{msg.author.display_name}: {c}")
            if not lines:
                await ctx.send("Nothing to summarize.")
                return
            prompt = (
                "Summarize in 2 witty condescending bullets. Be brief.\n\n"
                + "\n".join(reversed(lines))
            )
            await send_ai_reply(ctx, await get_ai_response(prompt, max_output_tokens=MAX_TOKENS_SHORT))
        except Exception as e:
            await ctx.send(_friendly_ai_error(e))


@bot.hybrid_command(name="choose", description="Pick one option (use | between choices)")
@app_commands.describe(choices="e.g. pizza | burgers | tacos")
@_cd_deco
async def choose(ctx, *, choices: str):
    _bump(cmd="choose")
    opts = [o.strip()[:120] for o in choices.split("|") if o.strip()][:12]
    if len(opts) < 2:
        await ctx.send(f"Need 2+ options: `{COMMAND_PREFIX}choose A | B`")
        return
    if ctx.interaction and not ctx.interaction.response.is_done():
        await ctx.defer()
    prompt = f"Pick exactly one: {opts}. One short sarcastic sentence why. No preamble."
    async with ctx.typing():
        try:
            await send_ai_reply(ctx, await get_ai_response(prompt, max_output_tokens=MAX_TOKENS_SHORT))
        except Exception as e:
            await ctx.send(_friendly_ai_error(e))


@bot.hybrid_command(name="meme", description="Random meme")
@_cd_deco
async def meme(ctx):
    _bump(cmd="meme")
    if ctx.interaction and not ctx.interaction.response.is_done():
        await ctx.defer()
    await _send_meme(ctx, title="Meme")


@bot.hybrid_command(name="dankmeme", description="Dank meme")
@_cd_deco
async def dankmeme(ctx):
    _bump(cmd="dankmeme")
    if ctx.interaction and not ctx.interaction.response.is_done():
        await ctx.defer()
    await _send_meme(ctx, "dankmemes", "Dank", discord.Color.dark_purple())


@bot.hybrid_command(name="ping", description="Bot latency")
@_cd_deco
async def ping(ctx):
    _bump(cmd="ping")
    await ctx.send(f"Pong · `{round(bot.latency * 1000)}ms`")


@bot.hybrid_command(name="funfact", description="Random fun fact (Ai Not involved)")
@_cd_deco
async def funfact(ctx):
    _bump(cmd="funfact")
    try:
        await ctx.send(f"🧠 {randfacts.get_fact(True)}")
    except Exception:
        await ctx.send("Fact machine blanked. Retry.")


@bot.hybrid_command(name="info", description="Providers & status")
@_cd_deco
async def info(ctx):
    _bump(cmd="info")
    emb = discord.Embed(title="Bot info", color=discord.Color.blue())
    emb.add_field(name="Prefix", value=COMMAND_PREFIX, inline=True)
    emb.add_field(name="Cooldown", value=f"{CMD_COOLDOWN}s", inline=True)
    emb.add_field(
        name="Last AI",
        value=f"{last_provider}" + (f" · {last_provider_detail}" if last_provider_detail else ""),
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
    await ctx.send(embed=emb)


@bot.hybrid_command(name="usage", description="In-memory usage counters since boot")
@_cd_deco
async def usage(ctx):
    _bump(cmd="usage")
    up = int(time.time() - _usage["started"])
    h, m, s = up // 3600, (up % 3600) // 60, up % 60
    top = sorted(_usage["cmds"].items(), key=lambda x: -x[1])[:8]
    cmds = ", ".join(f"{k}:{v}" for k, v in top) or "none"
    emb = discord.Embed(
        title="Usage (RAM only · resets on restart)",
        color=discord.Color.green(),
        description=f"Uptime `{h}h{m}m{s}s`",
    )
    emb.add_field(
        name="AI calls",
        value=(
            f"total **{_usage['ai']}**\n"
            f"gemini `{_usage['gemini']}` · groq `{_usage['groq']}` · or `{_usage['openrouter']}`\n"
            f"errors `{_usage['errors']}`"
        ),
        inline=False,
    )
    emb.add_field(name="Commands", value=cmds[:1000], inline=False)
    await ctx.send(embed=emb)


if __name__ == "__main__":
    bot.run(DISCORD_TOKEN)
