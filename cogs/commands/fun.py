import discord
from discord.ext import commands
from discord.ui import LayoutView, TextDisplay, Separator, MediaGallery
import random
import aiohttp
import io
from typing import Optional
from discord import app_commands
from utils.Tools import blacklist_check, ignore_check
from utils.cv2 import CV2, build_container
from utils.text_safety import safe_text
from PIL import Image, ImageDraw, ImageFont, ImageOps

class Fun(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.giphy_api_key = "y3KcqQTdiS0RYcpNJrWn8hFGglKqX4is"

    async def fetch_giphy(self, query):
        async with aiohttp.ClientSession() as session:
            async with session.get(f"https://api.giphy.com/v1/gifs/search?api_key={self.giphy_api_key}&q={query}&limit=30&rating=pg") as resp:
                if resp.status != 200:
                    return None
                data = await resp.json()
                if data['data']:
                    return random.choice(data['data'])['images']['original']['url']
                else:
                    return None

    def random_emoji(self):
        return random.choice(["😂", "🤣", "😆", "😳", "🥴", "🙃", "😜"])

    async def action_command(self, ctx, user: discord.Member, action: str):
        gif_url = await self.fetch_giphy(action)
        if not gif_url:
            await ctx.send(view=CV2("😒 Error", "GIPHY API is sleeping. Try later!"))
            return
        view = LayoutView(timeout=None)
        gallery = MediaGallery()
        gallery.add_item(media=gif_url)
        view.add_item(build_container(
            TextDisplay(f"**{ctx.author.mention} {action}s {user.mention} {self.random_emoji()}**"),
            gallery
        ))
        await ctx.send(view=view)

    async def meter_command(self, ctx, title, user, text):
        await ctx.send(view=CV2(title, text))

    def _load_font(self, size: int):
        # Try a couple of common bundled fonts first, fall back to PIL's
        # scalable default (Pillow 10.1+) so this never crashes even if
        # neither font file is present on the host.
        for path in (
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "assets/fonts/minecraft.ttf",
        ):
            try:
                return ImageFont.truetype(path, size)
            except (OSError, IOError):
                continue
        try:
            return ImageFont.load_default(size=size)
        except TypeError:
            # Older Pillow without the size kwarg
            return ImageFont.load_default()

    async def _fetch_avatar_circle(self, member: discord.Member, diameter: int) -> Image.Image:
        async with aiohttp.ClientSession() as session:
            async with session.get(str(member.display_avatar.replace(size=256).url)) as resp:
                data = await resp.read()
        img = Image.open(io.BytesIO(data)).convert("RGBA")
        img = ImageOps.fit(img, (diameter, diameter), Image.LANCZOS)

        # Circular mask, supersampled for a smooth (non-jagged) edge.
        mask_size = diameter * 4
        mask = Image.new("L", (mask_size, mask_size), 0)
        ImageDraw.Draw(mask).ellipse((0, 0, mask_size, mask_size), fill=255)
        mask = mask.resize((diameter, diameter), Image.LANCZOS)

        out = Image.new("RGBA", (diameter, diameter), (0, 0, 0, 0))
        out.paste(img, (0, 0), mask)
        return out

    def _draw_heart_filled(self, draw: ImageDraw.ImageDraw, cx: int, cy: int, size: int, color):
        r = size // 4
        left_box = (cx - 2 * r, cy - 2 * r, cx, cy)
        right_box = (cx, cy - 2 * r, cx + 2 * r, cy)
        triangle = [
            (cx - 2 * r, cy - r),
            (cx + 2 * r, cy - r),
            (cx, cy + int(2.1 * r)),
        ]
        draw.ellipse(left_box, fill=color)
        draw.ellipse(right_box, fill=color)
        draw.polygon(triangle, fill=color)

    def _draw_heart(self, draw: ImageDraw.ImageDraw, cx: int, cy: int, size: int, color, outline=None, outline_width=0):
        if outline and outline_width:
            self._draw_heart_filled(draw, cx, cy, size + outline_width * 2, outline)
        self._draw_heart_filled(draw, cx, cy, size, color)

    def _ship_name(self, name1: str, name2: str, font) -> str:
        n1 = safe_text(name1, font, fallback="Mystery")
        n2 = safe_text(name2, font, fallback="Person")
        n1 = "".join(c for c in n1 if c.isalnum()) or "Mystery"
        n2 = "".join(c for c in n2 if c.isalnum()) or "Person"
        half1 = n1[: max(1, len(n1) // 2)]
        half2 = n2[len(n2) // 2 :] or n2
        return (half1 + half2).title()

    def _mood_label(self, percentage: int) -> str:
        if percentage >= 90:
            return "Soulmates 💞"
        if percentage >= 75:
            return "Great Match!"
        if percentage >= 50:
            return "Not Bad"
        if percentage >= 25:
            return "Could Be Better"
        return "Yikes... 😬"

    def _draw_progress_bar(self, draw, x, y, w, h, percentage, fg, bg, radius=None):
        radius = radius if radius is not None else h // 2
        draw.rounded_rectangle((x, y, x + w, y + h), radius=radius, fill=bg)
        fill_w = max(h, int(w * (percentage / 100)))
        if percentage > 0:
            draw.rounded_rectangle((x, y, x + fill_w, y + h), radius=radius, fill=fg)

    async def generate_ship_card(self, user1: discord.Member, user2: discord.Member, percentage: int) -> discord.File:
        scale = 2  # supersample for smoother edges, downscale at the end
        W, H = 700 * scale, 420 * scale
        canvas = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        draw = ImageDraw.Draw(canvas)

        avatar_size = 170 * scale
        avatar1 = await self._fetch_avatar_circle(user1, avatar_size)
        avatar2 = await self._fetch_avatar_circle(user2, avatar_size)

        heat = percentage / 100
        heart_color = (255, int(60 + (1 - heat) * 100), int(60 + (1 - heat) * 100), 255)

        # ── Title banner ────────────────────────────────────────────────
        title_font = self._load_font(30 * scale)
        ship_font = self._load_font(26 * scale)
        name_font = self._load_font(22 * scale)
        pct_font = self._load_font(22 * scale)
        mood_font = self._load_font(20 * scale)

        def draw_centered_text(text, cx, cy, font, fill):
            text = safe_text(text, font)
            bbox = draw.textbbox((0, 0), text, font=font)
            w, h = bbox[2] - bbox[0], bbox[3] - bbox[1]
            draw.text((cx - w / 2, cy - h / 2 - bbox[1]), text, font=font, fill=fill)

        # No emoji baked into the image itself — PIL/DejaVu can't render
        # color emoji glyphs (shows as a tofu box). The heart is drawn as
        # a vector shape below instead, and any emoji in the surrounding
        # message goes in the Discord message content, where the client
        # renders real emoji natively.
        draw_centered_text("MATCHMAKING", W // 2, int(30 * scale), title_font, (255, 255, 255, 255))
        draw_centered_text(self._ship_name(user1.display_name, user2.display_name, ship_font), W // 2, int(75 * scale), ship_font, heart_color)

        # ── Avatars + heart ─────────────────────────────────────────────
        left_x = int(W * 0.10)
        right_x = W - int(W * 0.10) - avatar_size
        avatar_y = int(H * 0.24)
        canvas.paste(avatar1, (left_x, avatar_y), avatar1)
        canvas.paste(avatar2, (right_x, avatar_y), avatar2)

        heart_cx, heart_cy = W // 2, avatar_y + avatar_size // 2
        self._draw_heart(draw, heart_cx, heart_cy, int(90 * scale), heart_color, outline=(255, 255, 255, 255), outline_width=int(3 * scale))

        draw_centered_text(user1.display_name[:16], left_x + avatar_size // 2, avatar_y + avatar_size + int(24 * scale), name_font, (255, 255, 255, 255))
        draw_centered_text(user2.display_name[:16], right_x + avatar_size // 2, avatar_y + avatar_size + int(24 * scale), name_font, (255, 255, 255, 255))

        # ── Progress bar ────────────────────────────────────────────────
        bar_w, bar_h = int(W * 0.7), int(22 * scale)
        bar_x = (W - bar_w) // 2
        bar_y = avatar_y + avatar_size + int(70 * scale)
        self._draw_progress_bar(draw, bar_x, bar_y, bar_w, bar_h, percentage, heart_color, (60, 60, 70, 255))
        draw_centered_text(f"{percentage}%", bar_x + bar_w + int(30 * scale), bar_y + bar_h // 2, pct_font, (255, 255, 255, 255))

        draw_centered_text(self._mood_label(percentage), W // 2, bar_y + bar_h + int(30 * scale), mood_font, (200, 200, 210, 255))

        canvas = canvas.resize((700, 420), Image.LANCZOS)
        buf = io.BytesIO()
        canvas.save(buf, format="PNG")
        buf.seek(0)
        return discord.File(buf, filename="ship.png")

    @commands.hybrid_command(name="shipp", aliases=["ship"], description="Ship two members together — leave blank for a random match!")
    @app_commands.describe(user1="First user (optional)", user2="Second user (optional)")
    @blacklist_check()
    @ignore_check()
    async def shipp(self, ctx, user1: Optional[discord.Member] = None, user2: Optional[discord.Member] = None):
        members = [m for m in ctx.guild.members if not m.bot]

        if user1 and user2:
            pass  # both explicitly given, ship exactly those two
        elif user1 and not user2:
            candidates = [m for m in members if m.id != user1.id]
            if not candidates:
                await ctx.send(view=CV2("😒 Error", "Not enough members in this server to ship with!"))
                return
            user2 = random.choice(candidates)
        else:
            # No users given at all → you're always user1, the match is random.
            user1 = ctx.author
            candidates = [m for m in members if m.id != user1.id]
            if not candidates:
                await ctx.send(view=CV2("😒 Error", "Not enough members in this server to ship with!"))
                return
            user2 = random.choice(candidates)

        percentage = random.randint(0, 100)

        async with ctx.typing():
            try:
                file = await self.generate_ship_card(user1, user2, percentage)
            except Exception as e:
                await ctx.send(view=CV2("😒 Error", f"Couldn't generate the ship card: {e}"))
                return

        # Shows as a normal blue mention for both users, but neither gets
        # pinged/notified — allowed_mentions(users=False) suppresses the
        # notification while Discord still renders <@id> as a mention.
        await ctx.send(
            content=f"❤️ **MATCHMAKING** ❤️\n▼ {user1.mention}\n▲ {user2.mention}",
            file=file,
            allowed_mentions=discord.AllowedMentions(users=False, roles=False, everyone=False),
        )

    @commands.command()
    @blacklist_check()
    @ignore_check()
    async def hug(self, ctx, user: discord.Member):
        await self.action_command(ctx, user, "hug")

    @commands.command()
    @blacklist_check()
    @ignore_check()
    async def kiss(self, ctx, user: discord.Member):
        await self.action_command(ctx, user, "kiss")

    @commands.command()
    @blacklist_check()
    @ignore_check()
    async def pat(self, ctx, user: discord.Member):
        await self.action_command(ctx, user, "pat")

    @commands.command()
    @blacklist_check()
    @ignore_check()
    async def slap(self, ctx, user: discord.Member):
        await self.action_command(ctx, user, "slap")

    @commands.command()
    @blacklist_check()
    @ignore_check()
    async def tickle(self, ctx, user: discord.Member):
        await self.action_command(ctx, user, "tickle")

    @commands.command()
    @blacklist_check()
    @ignore_check()
    async def cuddle(self, ctx, user: discord.Member):
        await self.action_command(ctx, user, "cuddle")

    @commands.command()
    @blacklist_check()
    @ignore_check()
    async def lick(self, ctx, user: discord.Member):
        await self.action_command(ctx, user, "lick")

    @commands.command()
    @blacklist_check()
    @ignore_check()
    async def nom(self, ctx, user: discord.Member):
        await self.action_command(ctx, user, "nom")

    @commands.command()
    @blacklist_check()
    @ignore_check()
    async def poke(self, ctx, user: discord.Member):
        await self.action_command(ctx, user, "poke")

    @commands.command()
    @blacklist_check()
    @ignore_check()
    async def stare(self, ctx, user: discord.Member):
        await self.action_command(ctx, user, "stare")

    @commands.command(aliases=["hifive"])
    @blacklist_check()
    @ignore_check()
    async def highfive(self, ctx, user: discord.Member):
        await self.action_command(ctx, user, "high five")

    @commands.command()
    @blacklist_check()
    @ignore_check()
    async def bite(self, ctx, user: discord.Member):
        await self.action_command(ctx, user, "bite")

    @commands.command()
    @blacklist_check()
    @ignore_check()
    async def hello(self, ctx, user: discord.Member):
        await self.action_command(ctx, user, "greet hello")

    @commands.command()
    @blacklist_check()
    @ignore_check()
    async def punch(self, ctx, user: discord.Member):
        await self.action_command(ctx, user, "punch")

    @commands.command(aliases=["holdhands"])
    @blacklist_check()
    @ignore_check()
    async def handholding(self, ctx, user: discord.Member):
        await self.action_command(ctx, user, "hold hands")

    @commands.command()
    @blacklist_check()
    @ignore_check()
    async def kill(self, ctx, user: discord.Member):
        await self.action_command(ctx, user, "anime kill")

    @commands.command()
    @blacklist_check()
    @ignore_check()
    async def hold(self, ctx, user: discord.Member):
        await self.action_command(ctx, user, "hold")

    @commands.command()
    @blacklist_check()
    @ignore_check()
    async def wave(self, ctx, user: discord.Member):
        await self.action_command(ctx, user, "wave")

    @commands.command()
    @blacklist_check()
    @ignore_check()
    async def boop(self, ctx, user: discord.Member):
        await self.action_command(ctx, user, "boop")

    @commands.command()
    @blacklist_check()
    @ignore_check()
    async def snuggle(self, ctx, user: discord.Member):
        await self.action_command(ctx, user, "snuggle")

    @commands.command()
    @blacklist_check()
    @ignore_check()
    async def bully(self, ctx, user: discord.Member):
        await self.action_command(ctx, user, "anime bully")

    @commands.command()
    @blacklist_check()
    @ignore_check()
    async def coinflip(self, ctx):
        result = random.choice(["Heads", "Tails"])
        await ctx.send(view=CV2("🪙 Coin Flip", f"**Result: {result}**"))

    @commands.command()
    @blacklist_check()
    @ignore_check()
    async def dice(self, ctx):
        result = random.randint(1, 6)
        await ctx.send(view=CV2("🎲 Dice Roll", f"**You rolled a {result}!**"))

    @commands.command(name="8ball")
    @blacklist_check()
    @ignore_check()
    async def eight_ball(self, ctx, *, question: str):
        responses = ["It is certain.", "Without a doubt.", "You may rely on it.",
                     "Ask again later.", "Better not tell you now.",
                     "Don't count on it.", "My sources say no.", "Very doubtful."]
        await ctx.send(view=CV2("🎱 Magic 8Ball", f"**Q:** {question}\n**A:** {random.choice(responses)}"))

    @commands.command()
    @blacklist_check()
    @ignore_check()
    async def truth(self, ctx):
        questions = [
            "What's the most embarrassing thing that's happened to you?",
            "What's a secret you've never told anyone here?",
            "Who's your celebrity crush?",
            "What's the weirdest dream you've ever had?",
            "What's your biggest fear?",
            "What's the last lie you told?",
            "What's your most unpopular opinion?",
            "What's the most trouble you've ever gotten into?",
            "What's a habit you're trying to break?",
            "Who's the last person you stalked on social media?",
        ]
        await ctx.send(view=CV2("🤔 Truth", random.choice(questions)))

    @commands.command()
    @blacklist_check()
    @ignore_check()
    async def dare(self, ctx):
        dares = [
            "Send the last photo in your camera roll.",
            "Type with your eyes closed for the next message.",
            "Text your crush 'hi' right now.",
            "Speak in an accent for the next 10 minutes.",
            "Let the group pick your profile picture for a day.",
            "Do 10 push-ups right now.",
            "Sing the chorus of your favorite song here.",
            "Change your nickname to something silly for an hour.",
            "Tell a joke, and it has to actually be funny.",
            "Send a voice message doing your best impression of someone in this server.",
        ]
        await ctx.send(view=CV2("😈 Dare", random.choice(dares)))

    async def _fetch_image_url(self, api_url: str, json_path: list):
        async with aiohttp.ClientSession() as session:
            async with session.get(api_url) as resp:
                if resp.status != 200:
                    return None
                data = await resp.json()
        for key in json_path:
            data = data[key]
        return data

    @commands.command()
    @blacklist_check()
    @ignore_check()
    async def cute(self, ctx):
        url = await self._fetch_image_url("https://api.thecatapi.com/v1/images/search", [0, "url"])
        if not url:
            await ctx.send(view=CV2("😒 Error", "Couldn't fetch a cute pic right now, try again later!"))
            return
        view = LayoutView(timeout=None)
        gallery = MediaGallery()
        gallery.add_item(media=url)
        view.add_item(build_container(TextDisplay("**Aww, here you go! 🥰**"), gallery))
        await ctx.send(view=view)

    @commands.command()
    @blacklist_check()
    @ignore_check()
    async def mydog(self, ctx):
        url = await self._fetch_image_url("https://dog.ceo/api/breeds/image/random", ["message"])
        if not url:
            await ctx.send(view=CV2("😒 Error", "Couldn't fetch a dog pic right now, try again later!"))
            return
        view = LayoutView(timeout=None)
        gallery = MediaGallery()
        gallery.add_item(media=url)
        view.add_item(build_container(TextDisplay("**Woof! 🐶**"), gallery))
        await ctx.send(view=view)

    @commands.command()
    @blacklist_check()
    @ignore_check()
    async def roast(self, ctx, user: discord.Member):
        roasts = [
            f"{user.mention} you're the reason shampoo has instructions!",
            f"{user.mention} you have something on your chin... no, the third one down!",
            f"{user.mention} your secrets are safe with me. I never even listen when you tell me them."
        ]
        await ctx.send(view=CV2("🔥 Roast Time", random.choice(roasts)))

    @commands.command()
    @blacklist_check()
    @ignore_check()
    async def iq(self, ctx, user: discord.Member = None):
        user = user or ctx.author
        await ctx.send(view=CV2("🧠 IQ Test", f"**{user.mention} has an IQ of {random.randint(50, 200)}!**"))

    @commands.command()
    @blacklist_check()
    @ignore_check()
    async def dumb(self, ctx, user: discord.Member = None):
        user = user or ctx.author
        await ctx.send(view=CV2("🤪 Dumbness Test", f"**{user.mention} is {random.randint(0, 100)}% dumb!**"))

    @commands.command()
    @blacklist_check()
    @ignore_check()
    async def simprate(self, ctx, user: discord.Member = None):
        user = user or ctx.author
        await ctx.send(view=CV2("😳 Simp Rate", f"**{user.mention} is {random.randint(0, 100)}% simp!**"))

    @commands.command()
    @blacklist_check()
    @ignore_check()
    async def toxic(self, ctx, user: discord.Member = None):
        user = user or ctx.author
        await ctx.send(view=CV2("☠️ Toxic Meter", f"**{user.mention} is {random.randint(0, 100)}% toxic!**"))

    @commands.command()
    @blacklist_check()
    @ignore_check()
    async def intelligence(self, ctx, user: discord.Member = None):
        user = user or ctx.author
        await ctx.send(view=CV2("🧠 Intelligence Meter", f"**{user.mention} has {random.randint(0, 200)} IQ Points!**"))

    @commands.command()
    @blacklist_check()
    @ignore_check()
    async def genius(self, ctx, user: discord.Member = None):
        user = user or ctx.author
        await ctx.send(view=CV2("🤓 Genius Rate", f"**{user.mention} is {random.randint(0, 100)}% genius!**"))

    @commands.command()
    @blacklist_check()
    @ignore_check()
    async def brainrate(self, ctx, user: discord.Member = None):
        user = user or ctx.author
        await ctx.send(view=CV2("🧠 Brain Power", f"**{user.mention} is using {random.randint(0, 100)}% of their brain!**"))

    @commands.command()
    @blacklist_check()
    @ignore_check()
    async def howhot(self, ctx, user: discord.Member = None):
        user = user or ctx.author
        await ctx.send(view=CV2("🔥 Hotness Meter", f"**{user.mention} is {random.randint(0, 100)}% hot!**"))

async def setup(bot):
    await bot.add_cog(Fun(bot))