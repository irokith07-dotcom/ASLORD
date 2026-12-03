import os
from dotenv import load_dotenv

load_dotenv()

TOKEN      = os.environ.get("TOKEN")
BRAND_NAME = os.environ.get("brand_name", "NOTU X")
NAME       = BRAND_NAME
BotName    = BRAND_NAME

server     = os.environ.get("SUPPORT_SERVER", "https://discord.gg/Pw97gjEfb")
serverLink = server
website    = os.environ.get("BOT_WEBSITE", "https://aslord.vercel.app/")
ch         = "https://discord.com/channels/699587669059174461/1271825678710476911"

# ── Brand color ────────────────────────────────────────────────────────────
# Edit BRAND_COLOR in .env as a hex string without the 0x prefix (e.g. 6D28D9)
# to change every embed's accent color from one place.
BRAND_COLOR = int(os.environ.get("BRAND_COLOR", "9333EA"), 16)

CMD_WEBHOOK_URL = os.getenv("CMD_WEBHOOK_URL")

# Banner image shown above the help panel. Leave empty to use the bot's own profile banner.
HELP_BANNER_URL = os.environ.get("HELP_BANNER_URL", "")

# ── Owner / Staff IDs ─────────────────────────────────────────────────────────
# Edit OWNER_IDS in .env — comma-separated, no spaces needed.
# Example:  OWNER_IDS = 870179991462236170,767979794411028491,1432771000629596225

def _parse_ids(env_key: str, defaults: list[int]) -> list[int]:
    raw = os.getenv(env_key, "").strip()
    if not raw:
        return defaults
    ids = [int(p.strip()) for p in raw.split(",") if p.strip().isdigit()]
    return ids or defaults

OWNER_IDS:     list[int] = _parse_ids("OWNER_IDS",     [870179991462236170])
OWNER_IDS_STR: list[str] = [str(i) for i in OWNER_IDS]

# Aliases kept for backwards compatibility with files that import these names
BOT_OWNER_IDS     = OWNER_IDS
BOT_OWNER_IDS_STR = OWNER_IDS_STR
STAFF_IDS         = OWNER_IDS
STAFF_IDS_STR     = OWNER_IDS_STR