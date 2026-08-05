# DiscordAI-bot — AETHER 30-Member Code Audit

**Date:** 2026-08-05  
**Project:** `discord_bot` → GitHub `SS-Actinium/DiscordAI-bot`  
**Process:** 30 parallel specialist lanes + Executive synthesis  
**Overall score:** 4/10  
**Ship verdict:** no-ship for public/multi-guild product until P0 docs+brand+authZ+privacy land; ship-with-fixes for private single-guild self-host only if operator uses .env.example (not README Claude path), accepts free-tier quota drain risk, and removes the help footer before any wider invite

## Executive summary

DiscordAI-bot’s live code is a viable private multi-provider hybrid bot (Gemini→Groq→OpenRouter key pools, hybrid slash/prefix, cooldowns, memes, fail-closed boot). Public readiness fails: README still sells Anthropic Claude/AI_PROVIDER and only !ask/!ping/!info; help embed footer is brand-toxic; any member can burn shared API keys with no role/guild gates; summarize sends others’ chat to third-party LLMs; deps unpinned, no tests/CI/semver. .env.example matches code—use it, not README. Verdict: no-ship public/multi-guild; private single-server only after README rewrite + footer fix, with operator-owned free-tier risk.

## Critical

- Rewrite README + all deploy env examples to Gemini/Groq/OpenRouter multi-key pools, full hybrid command list, and .env.example parity; remove all Claude/Anthropic/AI_PROVIDER claims
- Replace help embed footer ('Made by snatching water from childrens of africa.') with neutral bot branding/version
- Gate AI spend paths (ask/roast/summarize/choose/@mention) with guild allowlist and/or role/owner checks; do not rely on slash ACL alone (prefix + mention bypass)
- Gate or redesign summarize: no third-party export of other users’ messages without consent/notice; anonymize or require elevated permission
- Add per-guild and global AI concurrency/budget caps—per-user 10s cooldown alone cannot protect multi-guild free/paid keys

## High

- Call _is_key_exhausted_error before mark_exhausted; stop cooldowns on empty responses, timeouts, and non-quota errors
- Set _tree_synced only after successful tree.sync (or retry in setup_hook); current sticky-fail leaves slash missing until restart
- Split cooldowns: help/ping/info must not share AI bucket; add shared AI budget across ask/roast/summarize/choose/mention
- Slash /ask parity: attachments + clear limits vs prefix reply/attach; defer before slow I/O to avoid 3s interaction timeout
- Add .dockerignore (exclude .env, venv, .git) and non-root USER in Dockerfile; pin requirements (esp. google-genai, openai, discord.py)
- Add CHANGELOG + semver + minimal pytest (pure helpers) + GitHub Actions smoke CI
- Stop publishing key fingerprints/pool readiness to all members via /info; admin/owner-only ops surfaces
- Harden SASSY_PROMPT + roast/summarize with no-slurs/no-protected-class/playful-only rules; roast opt-in
- Close AsyncOpenAI/Gemini clients on shutdown; replace bot.close monkeypatch with proper lifecycle teardown
- Add hard wall-clock timeout around Gemini (and overall get_ai_response) so multi-key×provider cascades cannot hang

## Medium

- Document Discord invite scopes: applications.commands + Embed Links; message_content remains required
- Ephemeral slash errors/cooldowns; map auth failures to 'ask an admin' not 'Check .env' for end users
- MIME allowlist (image/*) + optional resize for attachments; strip vision payloads on non-vision fallbacks
- Stop full-clear of _mention_cd at 256—use LRU/TTL eviction
- Record provider token usage if available; /usage call counts are not cost control
- Guild-only default or DM policy; lock public /usage ops vanity metrics
- Shared embed theme (color/author/footer); optional embeds for AI replies
- Modularize later: cogs + provider registry only if expanding beyond hobby monolith
- NSFW meme path: respect channel.is_nsfw() beyond meme-api nsfw flag
- Validate env ints at boot with safe defaults; avoid import-time ValueError on empty strings
- In-bot privacy notice naming Gemini/Groq/OpenRouter/meme-api for Discord policy transparency
- Sanitize exception strings before logging (provider payloads may contain sensitive fragments)

## Low

- funfact description typo ('Ai Not involved'); fix SASSY_PROMPT 'sarcastic,Women' wording
- Remove dead code: unused _cd object, unused _reply, dead exhaustion helper after wiring
- Optional soft presence statuses configurable for family/education servers
- docker-compose restart:unless-stopped + documented process supervision (no true HTTP health for pure WS bots)
- Optional guild-scoped slash sync for faster dev iteration
- Skip process_commands for other bots (early return on message.author.bot)

## Strengths

- Real multi-provider cascade with multi-key pools, masked labels, and fail-closed boot (DISCORD_TOKEN + ≥1 AI key)
- .env.example accurately documents live knobs (pools, models, cooldowns, token caps)
- Hybrid prefix+slash surface with defer on long paths; in-bot /help lists real commands
- Cost hygiene on happy path: MAX_TOKENS_*, MAX_PROMPT_CHARS, summarize/history caps, 4MB attach cap
- Friendly AI errors (no stack dumps to Discord); meme NSFW skip + Embed Links permission hint
- .gitignore correctly excludes .env with !.env.example; Dockerfile slim + PYTHONUNBUFFERED
- Honest /usage claim: RAM-only resets on restart—no fake persistence story in-product

## Recommended roadmap

1. P0: README + deploy docs rewrite to match main.py/.env.example (kill Claude/AI_PROVIDER)
2. P0: Replace offensive help footer; soft-land brand/voice for public invites
3. P0: AuthZ gates + shared AI budget (role/guild allowlist; admin-only info/usage)
4. P0: Privacy gate on summarize/reply-context third-party export + in-bot provider notice
5. P1: Wire exhaustion classifier; Gemini + overall failover timeouts; stop over-cooling keys
6. P1: Tree sync success-only flag / setup_hook; slash ask defer + attachment parity
7. P1: .dockerignore + non-root Docker; pin/lock deps
8. P1: CHANGELOG v0.x, annotated tag, minimal unit tests + CI smoke
9. P2: Token metering, structured logs, concurrency semaphore
10. P2: Safety prompt hardening for roast/summarize; channel NSFW for memes
11. P3: Cogs/packages + provider registry only if multi-contributor or multi-product reuse

## Per-specialist scores

| # | Role | Score | Domain risk | Top fix |
|---|------|-------|-------------|--------|
| 1 | Executive Orchestrator (01-executive) | 5/10 | 7/10 | Rewrite README and public positioning to match Gemini/Groq/OpenRouter hybrid reality, strip brand-risk copy, then only modularize main.py if you expand beyond single-guild hobby. |
| 2 | Product Manager (02-product) | 4/10 | 8/10 | Rewrite README and all deploy examples to match main.py and .env.example: Gemini/Groq/OpenRouter multi-key pools, full hybrid command list, slash + Discord scopes/permissions—retire all Anthropic/AI_PROVIDER claims. |
| 3 | Project / Delivery Manager (03-project-mgmt) | 3/10 | 7/10 | Treat README rewrite, CHANGELOG+semver, and pinned requirements as hard release gates before any further public ship of DiscordAI-bot. |
| 4 | UX Researcher (Discord) | 5/10 | 6/10 | Split cooldowns so help/ping/info never share the AI bucket, and make slash ask parity (attachments + clear reply limits) with ephemeral public-channel error replies. |
| 5 | UI/Embed Designer (05-ui-design) | 3/10 | 9/10 | Replace the help embed footer ("Made by snatching water from childrens of africa.") with professional bot branding and add a shared embed theme (color, author, footer) for help/info/usage/AI replies. |
| 6 | Software Architect (06-architecture) | 5/10 | 6/10 | Extract packages/cogs with setup_hook lifecycle and a provider registry so the working key-pool cascade is no longer trapped in a non-extensible main.py monolith. |
| 7 | Backend / Python Engineer (07-backend) | 6/10 | 7/10 | Stop treating every AI exception as key exhaustion, close AsyncOpenAI clients on shutdown, and replace the bot.close monkeypatch with a proper lifecycle hook. |
| 8 | API / Integrations Engineer (08-api-integrations) | 7/10 | 6/10 | Gate key cooldowns on real quota/auth errors and add a hard timeout around Gemini so the multi-provider chain cannot hang on a single stuck call. |
| 9 | AI / LLM Engineer (09-ai-engineering) | 7/10 | 6/10 | Gate multimodal to vision-capable models, strip/compress images on fallback, and record real token usage so cascade retries cannot silently multiply cost. |
| 10 | AuthZ / Discord Permissions (10-authz) | 3/10 | 8/10 | Gate all AI spend paths (ask/roast/summarize/choose/mention) behind guild allowlist + role or owner checks with one shared AI budget cooldown, and lock info/usage to admins only. |
| 11 | 11-security-appsec | 5/10 | 7/10 | Stop publishing any key fingerprint in Discord (!info), sanitize/redact exceptions before logging, and gate AI commands by role while allowing only validated image MIME types for attachments. |
| 12 | 12-security-abuse (Abuse / Rate-Limit Security) | 4/10 | 8/10 | Introduce a shared AI cost budget (per-user + per-guild + global concurrency) and only mark keys exhausted on true quota/auth errors; stop full-clear of the mention cooldown map. |
| 13 | Privacy / Compliance (13-privacy) | 3/10 | 8/10 | Block or gate summarize/ask-reply so third-party channel text is not sent to Gemini/Groq/OpenRouter without clear guild consent, anonymization, and an in-bot privacy notice naming those providers. |
| 14 | DevOps / Docker (14-devops) | 4/10 | 7/10 | Add non-root USER, a strict .dockerignore (or COPY only app files), pin deps, and refresh deploy docs so Docker ships match Gemini/Groq/OpenRouter env config. |
| 15 | GitHub / CI-CD Engineer (15-cicd) | 3/10 | 8/10 | Add .github/workflows/ci.yml (pip install + syntax/import smoke + pure-unit tests), pin requirements (or lock file), add .dockerignore, and introduce CHANGELOG + annotated v0.x tags. |
| 16 | SRE / Reliability (16-sre) | 5/10 | 7/10 | Solid session/task re-entrancy guards and startup fail-closed config, but sticky tree-sync failure and blanket key cooldowns create prolonged silent capacity loss without process-level recovery guidance. |
| 17 | 17-observability (Observability Engineer) | 4/10 | 7/10 | Add structured JSON logs with per-request correlation IDs, export counters/latency (or scrapeable metrics), and complete error accounting so quota and failure rates are alertable beyond Discord /usage. |
| 18 | Performance Engineer (18-performance) | 6/10 | 7/10 | Add a hard wall-clock budget and smarter stop conditions to get_ai_response so multi-key×provider cascades cannot stack ~60s timeouts, and drop attachment bytes after the first successful provider. |
| 19 | QA Lead (19-qa) | 3/10 | 8/10 | Ship a minimal pytest suite for pure helpers plus hybrid defer/empty-prompt/limit races before relying on this bot in production. |
| 20 | QA Edge-Case Specialist (20-qa-edge) | 6/10 | 7/10 | Empty AI replies burn key cooldowns, and the mention map full-clear plus dead-reply abort are the highest-impact edge-case failure modes under real load. |
| 21 | Supply Chain / Dependencies (21-deps) | 3/10 | 7/10 | Pin every direct dependency to exact versions (especially google-genai, openai, discord.py, aiohttp), generate a lockfile with hashes, and install via pip --require-hashes in Docker. |
| 22 | Documentation Engineer (22-docs) | 3/10 | 8/10 | Rewrite README end-to-end to match main.py: Gemini→Groq→OpenRouter (no Claude/AI_PROVIDER), hybrid slash+prefix command list, and env/deploy vars identical to .env.example. |
| 23 | Developer Experience (23-dx) | 4/10 | 8/10 | Rewrite README and deploy snippets to match Gemini/Groq/OpenRouter hybrid setup and .env.example so first-run onboarding no longer follows dead Claude/AI_PROVIDER paths. |
| 24 | Content / Community Voice (24-content) | 3/10 | 8/10 | Replace the Africa/children help footer immediately and harden SASSY_PROMPT plus roast/summarize prompts with explicit no-slurs, no-protected-class, playful-only, no-real-harm rules (and optional roast opt-in). |
| 25 | Community / Support (25-community) | 5/10 | 7/10 | Rewrite README as an operator runbook for Gemini/Groq/OpenRouter multi-key pools, cooldowns, and !info/!usage recovery—and stop telling end users to Check .env. |
| 26 | Finance / Cost Control (26-cost) | 5/10 | 7/10 | Add per-guild and global daily AI caps plus free-first routing; current design only rate-limits per user and can cascade spend across every key and provider on a single message. |
| 27 | Maintenance Engineer (27-maintenance) | 4/10 | 7/10 | Rewrite README to the real Gemini/Groq/OpenRouter hybrid surface, pin requirements (esp. google-genai), and re-validate default model IDs—especially OpenRouter :free—on a scheduled refresh. |
| 28 | Knowledge Intelligence (28-knowledge) | 5/10 | 6/10 | Strong in-process multi-provider key-pool and limit patterns, but docs are wrong (Anthropic vs live Gemini/Groq/OpenRouter), SECURITY least-privilege/rate-limit lessons are not productized, and reusable modules are not extracted for other bots. |
| 29 | Research / Discord Best Practice (29-research) | 6/10 | 5/10 | Hybrid commands and slash defer are solid, but move tree sync into setup_hook (optionally guild-scoped), add applications.commands to invite docs, and split into cogs before the monolith hardens further. |
| 30 | Release Manager / Prod Gate (30-release) | 4/10 | 7/10 | No-ship for public multi-guild production until README/.env/deploy docs match code, deps are pinned with semver+CHANGELOG, Docker excludes secrets and drops root; private single-server ship only with operator-owned risk on free API quotas. |

---
*Generated by workflow `discord-bot-30-audit` — AETHER agency.*
