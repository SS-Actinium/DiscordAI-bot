# Discord AI Bot

**Version:** 0.3.0  
**Stack:** Python 3.11 · [discord.py](https://github.com/Rapptz/discord.py) hybrid commands · Gemini → Groq → OpenRouter  

A production-hardened Discord bot with multi-provider AI failover, key pools, cooldowns, guild/role gates, and privacy controls for chat summarization.

> **Not Claude/Anthropic.** Providers are **Google Gemini**, **Groq**, and **OpenRouter** only.

---

## Features

| Area | What you get |
|------|----------------|
| AI | `ask`, `roast`, `summarize`, `choose`, `@mention` short ask |
| Fun | `meme`, `dankmeme`, `funfact` |
| Ops | `ping`, `info`, `usage`, `privacy`, `help` |
| Hybrid | Prefix (`!` default) **and** slash `/` |
| Providers | Gemini → Groq → OpenRouter cascade + multi-key rotation |
| Safety | Role/guild allowlists, AI budgets, MIME allowlist, admin ops |
| Privacy | Summarize requires Manage Messages (default); names anonymized |

---

## Commands

| Command | Description | Notes |
|---------|-------------|--------|
| `/help` · `!help` | Command list | Light cooldown |
| `/ask` · `!ask` | Ask AI | Optional image; reply-context on prefix |
| `/roast` · `!roast` | Light roast | Others need Manage Messages (default) |
| `/summarize` · `!summarize` | Recent chat summary | Manage Messages + anonymize |
| `/choose` · `!choose` | `A \| B \| C` | AI pick |
| `@Bot hi` | Short AI reply | Same AI budgets |
| `/meme` `/dankmeme` `/funfact` | Fun | Meme API / randfacts |
| `/privacy` | Data notice | Names Gemini, Groq, OpenRouter, meme-api |
| `/info` `/usage` | Status / counters | Key details & usage: **admins** by default |
| `/ping` | Latency | |

---

## Prerequisites

- Python **3.11+** (3.10 may work; CI uses 3.11)
- Discord application + bot token
- At least one AI key: **Gemini** and/or **Groq** and/or **OpenRouter**

### Discord Developer Portal

1. [Discord Developer Portal](https://discord.com/developers/applications) → New Application → Bot  
2. **Bot → Privileged Gateway Intents → enable MESSAGE CONTENT INTENT** (required for `!` commands and `@mention`)  
3. Copy the bot token into `.env` as `DISCORD_TOKEN`  
4. OAuth2 → URL Generator:
   - **Scopes:** `bot`, `applications.commands`
   - **Bot permissions:** Send Messages, Embed Links, Read Message History, View Channels  
5. Invite the bot with the generated URL  

---

## Quick start

```bash
git clone https://github.com/SS-Actinium/DiscordAI-bot.git
cd DiscordAI-bot
python -m venv venv
# Windows: venv\Scripts\activate
# Unix:    source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# edit .env — set DISCORD_TOKEN and at least one AI key
python main.py
```

---

## Environment

Copy `.env.example` → `.env`. Important variables:

| Variable | Purpose |
|----------|---------|
| `DISCORD_TOKEN` | Bot token (**required**) |
| `GEMINI_API_KEY` / `_2` / `GEMINI_API_KEYS` | Gemini keys |
| `GROQ_API_KEY` / … | Groq keys |
| `OPENROUTER_API_KEY` / … | OpenRouter keys |
| `GEMINI_MODEL` | Default `gemini-2.0-flash` |
| `GROQ_MODEL` | Default `llama-3.1-8b-instant` |
| `OPENROUTER_MODEL` | Default free Llama 3.3 instruct |
| `AI_COOLDOWN_SECONDS` | Per-user AI command cooldown (default 10) |
| `LIGHT_COOLDOWN_SECONDS` | help/ping/meme (default 3) |
| `GLOBAL_AI_CONCURRENCY` | Max concurrent AI calls (default 3) |
| `GUILD_AI_PER_MINUTE` | Per-guild AI budget (default 20) |
| `USER_AI_PER_MINUTE` | Per-user AI budget (default 6) |
| `ALLOWED_GUILD_IDS` | Comma snowflakes; empty = all |
| `AI_ALLOWED_ROLE_IDS` | Empty = all members (subject to other gates) |
| `ALLOW_DMS` | Default `false` |
| `OPS_REQUIRE_ADMIN` | Restrict full `/info` + `/usage` (default `true`) |
| `SUMMARIZE_REQUIRE_MANAGE_MESSAGES` | Default `true` |
| `SUMMARIZE_ANONYMIZE` | Default `true` |
| `AI_TIMEOUT_SECONDS` | Overall AI wall clock (default 45) |
| `GUILD_SYNC_ID` | Optional guild for faster slash sync in dev |

See `.env.example` for the full list.

---

## Deploy

### Docker

```bash
docker build -t discord-ai-bot .
docker run -d --name discord-bot --env-file .env --restart unless-stopped discord-ai-bot
```

Or:

```bash
docker compose up -d
```

Image runs as non-root (`uid 10001`). `.dockerignore` keeps `.env` / `venv` out of the build context.

### Render / Railway / VPS

- **Start:** `python main.py`  
- **Env:** set the same variables as `.env.example` (not legacy Claude keys)  
- Use a process supervisor (`systemd`, Docker `restart: unless-stopped`) — this is a **websocket client**, not an HTTP server (no HTTP healthcheck).

---

## Troubleshooting

### `PrivilegedIntentsRequired`

Discord rejected the gateway login because **Message Content Intent** is off.

1. https://discord.com/developers/applications → your app → **Bot**  
2. **Privileged Gateway Intents** → turn **ON** *Message Content Intent*  
3. Save → restart: `python main.py`  

Do **not** need Presence or Server Members intents for this bot.

### `PyNaCl is not installed` / `davey is not installed`

Safe to ignore unless you add **voice** features. This bot is text-only.

### Install deps

```bash
pip install -r requirements.txt
```

(Note: the file is `requirements.txt`, plural.)

---

## Privacy & security

- Prompts, optional images, and summarize history are sent to **third-party** Gemini / Groq / OpenRouter APIs.  
- Memes: **meme-api.com**.  
- No durable chat store on disk; `/usage` is RAM-only and resets on restart.  
- Prefer private/single-guild installs unless you set `ALLOWED_GUILD_IDS`, role gates, and tight budgets.  
- Never commit `.env`. Rotate tokens if leaked.

---

## Development

```bash
pip install -r requirements.txt
pytest -q
```

CI: `.github/workflows/ci.yml` — install, syntax check, pytest.

Version SSOT: `helpers.__version__` · changelog: `CHANGELOG.md`.

---

## Audit remediation (v0.3.0)

Addressed findings from the 2026-08-05 multi-department audit: docs parity, brand footer, AuthZ, privacy, budgets, key exhaustion logic, Docker hardening, tests/CI, ops surfaces, and safety prompts. See `CHANGELOG.md`.

---

## License

MIT — modify and deploy as you wish.

**Happy shipping.**
