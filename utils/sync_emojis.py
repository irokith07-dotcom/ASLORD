"""
Application Emoji Sync Utility
Reads all custom Discord emojis from utils/emoji.py, checks them against
the bot's application emojis, uploads any that are missing, and patches
emoji.py in-place with corrected IDs.

Controlled by EMOJI_SYNC in .env:
  EMOJI_SYNC="true"   → runs on every startup
  EMOJI_SYNC="false"  → skipped entirely

If emoji.py is patched (new uploads or ID fixes), the bot automatically
restarts so the fresh IDs are loaded into memory.

Call `run_sync(token)` once inside on_ready.
"""

import os
import re
import sys
import base64
import glob
import asyncio
import aiohttp
from io import BytesIO
from PIL import Image, ImageSequence
from colorama import Fore, Style, init

init(autoreset=True)

EMOJI_PY_PATH = os.path.join(os.path.dirname(__file__), "emoji.py")
BOT_ROOT = os.path.dirname(os.path.dirname(__file__))
MONOCHROME_MARKER = os.path.join(os.path.dirname(__file__), ".monochrome_emojis_done")
# PNGs in this folder are uploaded as-is (no recoloring) when emoji.py references their name.
# Name them *_bw so the monochrome step leaves them alone.
EMOJI_ASSET_DIR = os.path.join(BOT_ROOT, "assets", "emojis")


def _monochrome_image(data: bytes, animated: bool) -> tuple[bytes, str]:
    """Convert emoji art to crisp black/white while preserving transparency and GIF timing."""
    with Image.open(BytesIO(data)) as source:
        if animated and getattr(source, "n_frames", 1) > 1:
            frames = []
            durations = []
            for frame in ImageSequence.Iterator(source):
                rgba = frame.convert("RGBA")
                bw = Image.new("P", rgba.size)
                # Palette indices: 0=black, 1=white, 2=transparent.
                bw.putpalette([0, 0, 0, 255, 255, 255, 0, 0, 0] + [0, 0, 0] * 253)
                src = rgba.load()
                dst = bw.load()
                for y in range(rgba.height):
                    for x in range(rgba.width):
                        r, g, b, a = src[x, y]
                        if a < 128:
                            dst[x, y] = 2
                        else:
                            lum = (299 * r + 587 * g + 114 * b) // 1000
                            dst[x, y] = 1 if lum >= 150 else 0
                bw.info["transparency"] = 2
                frames.append(bw)
                durations.append(frame.info.get("duration", source.info.get("duration", 80)))
            out = BytesIO()
            frames[0].save(out, format="GIF", save_all=True, append_images=frames[1:],
                           duration=durations, loop=source.info.get("loop", 0),
                           disposal=2, optimize=False, transparency=2)
            return out.getvalue(), "image/gif"
        rgba = source.convert("RGBA")
        pixels = rgba.load()
        for y in range(rgba.height):
            for x in range(rgba.width):
                r, g, b, a = pixels[x, y]
                if a:
                    lum = (299 * r + 587 * g + 114 * b) // 1000
                    v = 255 if lum >= 150 else 0
                    pixels[x, y] = (v, v, v, a)
        out = BytesIO()
        rgba.save(out, format="PNG", optimize=True)
        return out.getvalue(), "image/png"


def _patch_references(old_tag: str, new_tag: str) -> bool:
    """Patch every Python source reference, not just the centralized emoji file."""
    changed = False
    for root, _, files in os.walk(BOT_ROOT):
        for filename in files:
            if not filename.endswith(".py"):
                continue
            path = os.path.join(root, filename)
            try:
                with open(path, "r", encoding="utf-8") as f:
                    original = f.read()
                updated_content = original.replace(old_tag, new_tag)
                if updated_content != original:
                    with open(path, "w", encoding="utf-8") as f:
                        f.write(updated_content)
                    changed = True
            except (OSError, UnicodeError):
                continue
    return changed


def _log(level: str, color: str, symbol: str, msg: str) -> None:
    print(f"{color}{symbol} {level}:{Style.RESET_ALL} {msg}")

def info(msg):    _log("EmojiSync", Fore.CYAN,    "◈", msg)
def success(msg): _log("EmojiSync", Fore.GREEN,   "✔", msg)
def warning(msg): _log("EmojiSync", Fore.YELLOW,  "↻", msg)
def error(msg):   _log("EmojiSync", Fore.RED,     "✖", msg)
def system(msg):  _log("EmojiSync", Fore.MAGENTA, "★", msg)


def _restart() -> None:
    """Replace the current process with a fresh copy of itself."""
    system(f"Restarting bot to load updated emoji IDs...")
    # Flush stdout so the message is visible before the process is replaced
    sys.stdout.flush()
    os.execv(sys.executable, [sys.executable] + sys.argv)


async def _fetch_emoji_image(session: aiohttp.ClientSession, emoji_id: str, animated: bool):
    ext = "gif" if animated else "webp"
    url = f"https://cdn.discordapp.com/emojis/{emoji_id}.{ext}"
    try:
        async with session.get(url, allow_redirects=True) as r:
            if r.status == 200:
                return await r.read()
    except Exception:
        pass
    return None


async def _upload_local_assets(session, app_id, app_emojis, content) -> int:
    """Upload ready-made emoji images from assets/emojis/ that emoji.py refers to
    but the application does not host yet. Returns how many were uploaded."""
    count = 0
    for path in sorted(glob.glob(os.path.join(EMOJI_ASSET_DIR, "*.png"))):
        name = os.path.splitext(os.path.basename(path))[0]
        if f":{name}:" not in content:
            continue
        if any(e.get("name") == name for e in app_emojis):
            continue
        try:
            with open(path, "rb") as fh:
                uri = "data:image/png;base64," + base64.b64encode(fh.read()).decode("ascii")
            async with session.post(
                f"https://discord.com/api/v10/applications/{app_id}/emojis",
                json={"name": name, "image": uri},
            ) as resp:
                if resp.status in (200, 201):
                    app_emojis.append(await resp.json())
                    count += 1
                    success(f"Uploaded local emoji asset: {name}")
                else:
                    warning(f"Could not upload asset {name} [HTTP {resp.status}]: {(await resp.text())[:300]}")
        except Exception as err:
            warning(f"Could not upload asset {name}: {err}")
        await asyncio.sleep(0.5)
    return count


async def run_sync(token: str) -> None:
    """
    Async emoji sync. Pass the bot token directly.
    Respects the EMOJI_SYNC env var — set to "false" to disable.
    Triggers an automatic restart when emoji.py is patched.
    """
    # ── Toggle check ──────────────────────────────────────────────────────────
    enabled = os.getenv("EMOJI_SYNC", "true").strip().lower()
    if enabled != "true":
        info(f"Disabled via EMOJI_SYNC={enabled!r} — skipping.")
        return

    monochrome_done = os.path.exists(MONOCHROME_MARKER)
    if not token:
        warning("No token provided — skipping EmojiSync.")
        return

    # ── Read emoji.py ─────────────────────────────────────────────────────────
    try:
        with open(EMOJI_PY_PATH, "r", encoding="utf-8") as f:
            content = f.read()
    except Exception as err:
        error(f"Could not read emoji.py ({err})")
        return

    matches = set(re.findall(r"<(a?):(\w+):(\d+)>", content))
    if not matches:
        info("No custom emojis found in emoji.py — nothing to sync.")
        return

    system(f"Starting Application Emoji Sync — {len(matches)} unique emojis found in emoji.py")

    headers = {
        "Authorization": f"Bot {token}",
        "Content-Type": "application/json",
    }

    async with aiohttp.ClientSession(headers=headers) as session:
        # Fetch bot application ID
        async with session.get("https://discord.com/api/v10/users/@me") as r:
            if r.status != 200:
                error(f"Failed to fetch bot info [HTTP {r.status}]")
                return
            app_id = (await r.json()).get("id")

        # Fetch existing application emojis
        async with session.get(f"https://discord.com/api/v10/applications/{app_id}/emojis") as r:
            if r.status != 200:
                error(f"Failed to fetch application emojis [HTTP {r.status}]")
                return
            data = await r.json()
            app_emojis: list = data.get("items", []) if isinstance(data, dict) else data

        info(
            f"Found {Fore.YELLOW}{len(matches)}{Style.RESET_ALL} templates "
            f"{Fore.LIGHTBLACK_EX}|{Style.RESET_ALL} "
            f"Application hosts {Fore.GREEN}{len(app_emojis)}{Style.RESET_ALL} emojis"
        )

        updated = False
        skipped = uploaded = fixed = failed = 0

        uploaded += await _upload_local_assets(session, app_id, app_emojis, content)

        for animated_str, name, old_id in matches:
            animated = animated_str == "a"

            existing = (
                next((e for e in app_emojis if e["id"] == old_id), None)
                or next((e for e in app_emojis if e["name"] == name), None)
            )

            if existing:
                new_id = existing["id"]
                real_animated = bool(existing.get("animated", False))
                real_prefix = "a" if real_animated else ""
                old_str = f"<{animated_str}:{name}:{old_id}>"
                new_str = f"<{real_prefix}:{existing['name']}:{new_id}>"
                id_changed = old_id != new_id
                prefix_changed = animated_str != real_prefix

                # Reuse a monochrome replacement if a previous run already created it.
                # Application emoji names must be unique, so never POST a duplicate *_bw.
                replacement_name = (name[:27] + "_bw") if len(name) > 30 else name + "_bw"
                replacement_existing = next(
                    (e for e in app_emojis if e.get("name") == replacement_name), None
                )
                if not monochrome_done and not name.endswith("_bw") and replacement_existing:
                    new_id = str(replacement_existing["id"])
                    real_animated = bool(replacement_existing.get("animated", real_animated))
                    real_prefix = "a" if real_animated else ""
                    new_str = f"<{real_prefix}:{replacement_existing['name']}:{new_id}>"
                    info(f"Reusing existing monochrome replacement: {replacement_name}")
                elif not monochrome_done and not name.endswith("_bw"):
                    image_data = await _fetch_emoji_image(session, str(new_id), real_animated)
                    if image_data:
                        try:
                            mono_data, mime = _monochrome_image(image_data, real_animated)
                            image_uri = f"data:{mime};base64," + base64.b64encode(mono_data).decode("ascii")
                            async with session.post(
                                f"https://discord.com/api/v10/applications/{app_id}/emojis",
                                json={"name": replacement_name, "image": image_uri},
                            ) as upload_response:
                                if upload_response.status in (200, 201):
                                    replacement = await upload_response.json()
                                    new_id = str(replacement["id"])
                                    real_animated = bool(replacement.get("animated", real_animated))
                                    real_prefix = "a" if real_animated else ""
                                    new_str = f"<{real_prefix}:{replacement['name']}:{new_id}>"
                                    app_emojis.append(replacement)
                                    success(f"Created monochrome replacement: {replacement_name}")
                                else:
                                    body = (await upload_response.text())[:500]
                                    warning(f"Could not create monochrome replacement for {name} [HTTP {upload_response.status}]: {body}")
                                    failed += 1
                                    await asyncio.sleep(0.5)
                                    continue
                            await asyncio.sleep(0.5)
                        except Exception as err:
                            warning(f"Could not convert existing emoji {name}: {err}")
                            failed += 1
                            continue
                    else:
                        warning(f"Could not download existing emoji {name} for recoloring")
                        failed += 1
                        continue

                if id_changed or prefix_changed or old_str != new_str:
                    content = content.replace(old_str, new_str)
                    _patch_references(old_str, new_str)
                    updated = True
                    fixed += 1
                else:
                    skipped += 1
                continue

            # Not found — upload it
            info(f"Uploading: {name} {Fore.LIGHTBLACK_EX}(not in application emojis)")

            image_data = await _fetch_emoji_image(session, old_id, animated)
            if not image_data:
                error(f"Could not download image for {name} [ID: {old_id}]")
                failed += 1
                continue
            try:
                image_data, mime = _monochrome_image(image_data, animated)
            except Exception as err:
                error(f"Could not convert {name} to black/white: {err}")
                failed += 1
                continue

            b64 = base64.b64encode(image_data).decode("utf-8")
            image_uri = f"data:{mime};base64,{b64}"

            async with session.post(
                f"https://discord.com/api/v10/applications/{app_id}/emojis",
                json={"name": name, "image": image_uri},
            ) as r2:
                if r2.status in (200, 201):
                    new_emoji = await r2.json()
                    new_id = new_emoji["id"]
                    old_str = f"<{animated_str}:{name}:{old_id}>"
                    new_str = f"<{animated_str}:{new_emoji['name']}:{new_id}>"
                    content = content.replace(old_str, new_str)
                    _patch_references(old_str, new_str)
                    app_emojis.append(new_emoji)
                    updated = True
                    uploaded += 1
                    success(f"Uploaded: {name} {Fore.LIGHTBLACK_EX}[saved as ID: {new_id}]")
                else:
                    resp_text = await r2.text()
                    error(f"Discord rejected {name} -> {resp_text}")
                    failed += 1

            # Small delay to respect Discord rate limits
            await asyncio.sleep(0.5)

    # ── Write patched emoji.py ────────────────────────────────────────────────
    if updated:
        try:
            with open(EMOJI_PY_PATH, "w", encoding="utf-8") as f:
                f.write(content)
            success("emoji.py patched in-place to reflect current API state.")
        except Exception as err:
            error(f"Could not write patched emoji.py ({err})")
            updated = False  # don't restart if we couldn't save

    # ── Summary ───────────────────────────────────────────────────────────────
    parts = []
    if skipped:  parts.append(f"{Fore.GREEN}{skipped} already matching{Style.RESET_ALL}")
    if fixed:    parts.append(f"{Fore.YELLOW}{fixed} ID mismatches fixed{Style.RESET_ALL}")
    if uploaded: parts.append(f"{Fore.CYAN}{uploaded} newly uploaded{Style.RESET_ALL}")
    if failed:   parts.append(f"{Fore.RED}{failed} failures{Style.RESET_ALL}")

    if parts:
        system("Sync complete: " + f" {Fore.LIGHTBLACK_EX}|{Style.RESET_ALL} ".join(parts))
    else:
        system("Sync complete: nothing to do.")

    # ── Auto-restart if emoji.py was changed ─────────────────────────────────
    if updated:
        _restart()