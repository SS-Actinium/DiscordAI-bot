# Discord AI Bot

A Discord bot that integrates with either Anthropic's Claude or Google's Gemini AI models to respond to user prompts.

## Features

- Respond to `!ask <prompt>` commands using AI models
- Supports both Claude (Anthropic) and Gemini (Google) as AI providers
- Simple ping and info commands for bot status
- Configurable via environment variables
- Ready for deployment to various platforms (Heroku, Render, Railway, Docker, VPS)

## Setup Instructions

### Prerequisites

- Python 3.8 or higher
- Discord account
- Discord Developer Application with a bot
- API key for either:
  - [Anthropic Claude](https://console.anthropic.com/)
  - OR [Google Gemini (Google AI Studio)](https://makersuite.google.com/app/apikey)

### 1. Create Discord Bot Application

1. Go to [Discord Developer Portal](https://discord.com/developers/applications)
2. Click "New Application", give it a name
3. Go to "Bot" tab → "Add Bot"
4. Under "Privileged Gateway Intents", enable:
   - **SERVER MEMBERS INTENT** (optional)
   - **MESSAGE CONTENT INTENT** (required to read message content)
5. Under "Bot" tab, click "Copy" to get your **Bot Token** (keep it secret!)
6. Under "OAuth2" → "URL Generator":
   - Select scopes: `bot`
   - Select bot permissions: `Send Messages`, `View Channels`, `Read Message History`
   - Copy the generated URL and invite the bot to your server

### 2. Get API Keys

#### For Claude (Anthropic):
- Sign up at https://console.anthropic.com/
- Create an API key under your account settings
- Save it as `ANTHROPIC_API_KEY`

#### For Gemini (Google):
- Go to https://makersuite.google.com/app/apikey
- Create an API key
- Save it as `GEMINI_API_KEY`

### 3. Setup Local Development

```bash
# Clone or create the project folder
mkdir discord_bot && cd discord_bot

# Copy the files from this repository (or copy-paste the provided code)

# Create a virtual environment (recommended)
python -m venv venv
source venv/bin/activate   # On Windows: venv\Scripts\activate

# Install dependencies
pip install -r requirements.txt
```

### 4. Configure Environment Variables

Create a `.env` file in the project root with:

```
DISCORD_TOKEN=your_discord_bot_token_here
# Choose ONE of the following:
ANTHROPIC_API_KEY=your_anthropic_key_here   # for Claude
# OR
GEMINI_API_KEY=your_gemini_key_here         # for Gemini
AI_PROVIDER=claude   # or "gemini"
COMMAND_PREFIX=!     # optional, default is "!"
```

You can copy `.env.example` to `.env` and fill in your values.

### 5. Run the Bot Locally

```bash
python main.py
```

You should see: `Logged in as <Bot Name>#1234`

### 6. Usage in Discord

In any channel where the bot has permission, type:

```
!ask What is the capital of France?
```

The bot will reply with the AI's response.

Other commands:
- `!ping` - Check if bot is responsive
- `!info` - Shows bot information

## Deployment Options

### Option A: Render (Free tier available)

1. Push code to a GitHub repository
2. In Render dashboard → "New" → "Web Service"
3. Connect your repo
4. Set:
   - **Environment**: Python 3
   - **Build Command**: `pip install -r requirements.txt`
   - **Start Command**: `python main.py`
5. Under "Environment", add:
   - `DISCORD_TOKEN`
   - `ANTHROPIC_API_KEY` or `GEMINI_API_KEY`
   - `AI_PROVIDER`
   - `COMMAND_PREFIX` (optional)
6. Deploy!

### Option B: Railway (Free tier available)

1. Push code to GitHub
2. In Railway → "New Project" → "Deploy from GitHub"
3. Set environment variables similarly
4. Railway will auto-detect the start command or you can set it manually

### Option C: Docker (Anywhere)

1. Create a `Dockerfile` (see below)
2. Build and run:
   ```bash
   docker build -t discord-ai-bot .
   docker run -d --name discord-bot \
     -e DISCORD_TOKEN=your_token \
     -e ANTHROPIC_API_KEY=your_key \
     -e AI_PROVIDER=claude \
     discord-ai-bot
   ```

### Option D: VPS / Cloud VM (AWS EC2, DigitalOcean, etc.)

1. Transfer files to your server
2. Install Python 3.8+ and pip
3. Follow the local setup steps above
4. Consider using a process manager like `pm2` or `systemd` to keep the bot running.

### Option E: Heroku (Free tier discontinued, but hobby tier works)

1. Install Heroku CLI
2. Login: `heroku login`
3. Create app: `heroku create your-bot-name`
4. Set config vars:
   ```bash
   heroku config:set DISCORD_TOKEN=your_token
   heroku config:set ANTHROPIC_API_KEY=your_anthropic_key   # or GEMINI_API_KEY
   heroku config:set AI_PROVIDER=claude   # or gemini
   ```
5. Deploy:
   ```bash
   git init
   heroku git:remote -a your-bot-name
   git add .
   git commit -m "Initial commit"
   git push heroku main
   ```

### Dockerfile (Optional)

```dockerfile
FROM python:3.11-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

ENV PYTHONUNBUFFERED=1

CMD ["python", "main.py"]
```

### .gitignore (Recommended)

```
# Byte-compiled / optimized / DLL files
__pycache__/
*.py[cod]
*$py.class

# C extensions
*.so

# Distribution / packaging
.Python
env/
build/
develop-eggs/
dist/
downloads/
eggs/
.eggs/
lib/
lib64/
parts/
sdist/
var/
wheels/
share/python-wheels/
*.egg-info/
.installed.cfg
*.egg

# PyInstaller
#  Usually these files are written by a python script from a manifest
#  before pyinstaller executes and injects elements that Don't want to be in the exe
#  and therefore do not trigger the pyinstaller cleanup.
#  *.manifest
#  *.spec

# Installer logs
pip-log.txt
pip-delete-this-directory.txt

# Unit test / coverage reports
htmlcov/
.tox/
.nox/
.coverage
.coverage.*
.cache
nosetests.xml
coverage.xml
*.cover
*.py,cover
.hypothesis/
.pytest_cache/

# Translations
*.mo
*.pot

# Django stuff:
*.log
local_settings.py
db.sqlite3
media

# Flask stuff:
instance/
.webassets-cache

# Scrapy stuff:
.scrapy

# Environment variables
.env
.env.*

# Virtual env
venv/
ENV/
env/

# IDE
.vscode/
.idea/
*.swp
*.swo
*~

# OS
.DS_Store
Thumbs.db
```

## Notes & Best Practices

- **Never commit your `.env` file** – add it to `.gitignore`
- Keep your bot token and API keys secret
- The bot only responds to commands that start with the prefix `!` (configurable)
- For production, consider setting up logging and error handling
- Respect Discord's rate limits and Terms of Service
- If you experience rate limits from the AI provider, consider adding retry logic or caching

## Troubleshooting

- **Bot not responding**: Ensure the `MESSAGE CONTENT INTENT` is enabled in the Discord Developer Portal.
- **API errors**: Verify your API key is correct and has sufficient quota.
- **Dependency issues**: Try upgrading pip and reinstalling: `python -m pip install --upgrade pip` then `pip install -r requirements.txt`
- **Command not found**: Check that the command prefix matches what you set in `.env`

## License

MIT License – feel free to modify and deploy as you wish!

Happy coding! 🚀