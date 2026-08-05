# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/).

## [0.3.0] — 2026-08-05

### Added
- AuthZ: guild allowlist, AI role allowlist, admin ops gate, DM policy
- Cost controls: global AI concurrency, per-guild and per-user per-minute budgets
- Split cooldowns: AI vs light (help/ping/meme)
- `/privacy` command and help-surface privacy notice
- Summarize privacy: Manage Messages required (default), anonymized names
- Roast safety: disabled flag, Manage Messages to roast others
- Image MIME allowlist; slash `/ask` optional image attachment
- Overall + per-provider AI timeouts; key cooldown only on real quota/auth errors
- TTL/LRU mention cooldown map (no full wipe)
- Best-effort token usage counters on `/usage` (admins)
- `helpers.py` pure utilities + pytest suite + GitHub Actions CI
- `.dockerignore`, non-root Docker user, `docker-compose.yml`
- Neutral branded embeds / footer with version

### Changed
- README rewritten for Gemini → Groq → OpenRouter (removed Claude/Anthropic docs)
- Friendly end-user errors no longer say "check `.env`"
- Tree sync only marks success after `setup_hook` sync succeeds
- Proper `AIBot.close()` lifecycle (HTTP session + provider clients)
- Pinned dependencies in `requirements.txt`
- Default Gemini model default `gemini-2.0-flash` (override via env)

### Fixed
- Offensive help footer removed
- Empty AI responses no longer burn long key cooldowns
- Bot messages no longer re-enter command processing
- Exception logs sanitized for secret-like fragments

### Security
- Ops surfaces (`/info` key details, `/usage`) admin/owner by default
- Fail-closed config still required at boot; budgets reduce multi-guild quota drain

## [0.2.0] — 2026-prior

### Added
- Multi-provider AI, hybrid commands, Docker skeleton, `.env.example`

[0.3.0]: https://github.com/SS-Actinium/DiscordAI-bot/releases/tag/v0.3.0
