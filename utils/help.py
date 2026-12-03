import asyncio
import re
import discord
from utils.Tools import *
from utils.config import BRAND_COLOR
from utils.emoji import REWIND, PREVIOUS, NEXT, FORWARD, DELETE, HOME

# Until EmojiSync has uploaded the red trash and patched its ID, fall back to a normal emoji.
if DELETE.endswith(":1>"):
    DELETE = "\U0001F5D1\ufe0f"

try:
    from utils.config import HELP_BANNER_URL
except Exception:  # config without the new setting
    HELP_BANNER_URL = ""

ARROW = "➜"

# Discord Components V2 limits: 4000 characters of text and 40 components per message.
PAGE_CHAR_BUDGET = 3300
PAGE_BLOCK_BUDGET = 6
BLOCK_CHAR_BUDGET = 1700

_banner_cache = {"url": None, "done": False}


async def get_banner_url(bot):
    """HELP_BANNER_URL from .env wins; otherwise the bot's own profile banner
    (fetched once, then cached so the help command never waits on it again)."""
    if HELP_BANNER_URL:
        return HELP_BANNER_URL
    if _banner_cache["done"]:
        return _banner_cache["url"]
    _banner_cache["done"] = True
    try:
        user = await asyncio.wait_for(bot.fetch_user(bot.user.id), timeout=3)
        if user.banner:
            _banner_cache["url"] = user.banner.url
    except Exception:
        pass
    return _banner_cache["url"]


class Dropdown(discord.ui.Select):

    def __init__(self, ctx, options, placeholder="Choose a Category for Help"):
        super().__init__(placeholder=placeholder,
                         min_values=1,
                         max_values=1,
                         options=options)
        self.invoker = ctx.author

    async def callback(self, interaction: discord.Interaction):
        if self.invoker == interaction.user:
            index = self.view.find_index_from_select(self.values[0])
            await self.view.set_page(index or 0, interaction)
        else:
            await interaction.response.send_message(
                "You must run this command to interact with it.", ephemeral=True)


def _short_desc(command):
    """First line of the best description we can find (help -> description -> docstring)."""
    text = command.help or getattr(command, "description", None) or command.short_doc or ""
    text = text.strip().splitlines()[0].strip() if text.strip() else ""
    if len(text) > 120:
        text = text[:117] + "..."
    return text


def _chip_chunks(chips, budget=BLOCK_CHAR_BUDGET):
    """Split a long chip list into several comma-separated blocks."""
    out, cur, size = [], [], 0
    for c in chips:
        if cur and size + len(c) + 3 > budget:
            out.append(" , ".join(cur))
            cur, size = [], 0
        cur.append(c)
        size += len(c) + 3
    if cur:
        out.append(" , ".join(cur))
    return out


def _chunk_lines(lines, budget=BLOCK_CHAR_BUDGET):
    """Group lines into text blocks no longer than `budget` characters."""
    blocks, cur, size = [], [], 0
    for line in lines:
        if cur and size + len(line) + 1 > budget:
            blocks.append("\n".join(cur))
            cur, size = [], 0
        cur.append(line)
        size += len(line) + 1
    if cur:
        blocks.append("\n".join(cur))
    return blocks


_EMOJI_RE = re.compile(r"<a?:\w+:\d+>")


def _two_columns(fields):
    """Turn the Main / Extra feature fields into one side-by-side block.

    Components V2 cannot place two text blocks next to each other, so each row
    carries one Main item and one Extra item on the same line."""
    cols = []
    for name, value in fields:
        rows = [ln.strip() for ln in value.replace(">>>", "").split("\n") if ln.strip()]
        cols.append((name.strip(), rows))
    left_name, left = cols[0]
    right_name, right = cols[1]

    def vis(t):
        return len(_EMOJI_RE.sub("EE", t))   # custom emoji ~ 2 characters wide

    width = max(vis(x) for x in left) if left else 0
    lines = [f"**{left_name}**" + "\u2003" * 6 + f"**{right_name}**"]
    for i in range(max(len(left), len(right))):
        l = left[i] if i < len(left) else ""
        r = right[i] if i < len(right) else ""
        pad = "\u2007" * max(0, int((width - vis(l)) * 1.1)) if r else ""
        lines.append(f"{l}{pad}\u2003\u2503\u2003{r}" if r else l)
    return lines


_TAG_RE = re.compile(r"<(a?):\w+:(\d+)>")


def _fit_field(value, limit=1024):
    """Tidy a field value and guarantee it fits Discord's 1024 character cap.

    Discord renders a custom emoji from its ID only, so when the list is too
    long the emoji *names* are shortened (``<:New_bw:123>`` -> ``<:e:123>``).
    The icons look exactly the same; no emoji is ever swapped or dropped.
    Returns (value, line_count)."""
    lines = [ln.strip() for ln in value.replace(">>>", "").split("\n") if ln.strip()]

    def build(ls):
        return ">>> " + "\n".join(ls) if ls else "\u200b"

    text = build(lines)
    if len(text) > limit:
        lines = [_TAG_RE.sub(r"<\1:e:\2>", ln) for ln in lines]
        text = build(lines)
    while len(text) > limit and len(lines) > 1:
        lines.pop()
        text = build(lines)
    return text[:limit], max(len(lines), 1)


class View(discord.ui.View):

    def __init__(self, mapping: dict, ctx, homeembed, ui: int, banner_url=None):
        super().__init__(timeout=None)
        self.mapping = mapping
        self.ctx = ctx
        self.index = 0
        self.current_page = 0
        self.ui = ui
        self.banner_url = banner_url or HELP_BANNER_URL or None
        self.label_index = {}
        self.embeds = []

        self.options, self.pages, self.total_pages = self.gen_pages(homeembed)
        self._rebuild()

    # ------------------------------------------------------------------ UI
    def _rebuild(self):
        self.clear_items()
        page = self.pages[self.index]
        footer = f"• Help page {self.index + 1}/{self.total_pages} | Requested by: {self.ctx.author.display_name}"
        try:
            avatar = self.ctx.bot.user.display_avatar.url
        except Exception:
            avatar = None

        embed = discord.Embed(color=BRAND_COLOR)
        if page.get('title'):
            embed.title = page['title']
        desc = [page['description']] if page.get('description') else []
        desc += page.get('blocks', [])
        if desc:
            embed.description = "\n\n".join(desc)

        fields = page.get('fields', [])
        if len(fields) == 2:
            # Main Features | Extra Features as two inline columns. The quote bar on the
            # Extra column is the dividing line. (Phones stack inline fields vertically.)
            (ln, lv), (rn, rv) = fields
            lv, _ = _fit_field(lv)
            rv, _ = _fit_field(rv)
            embed.add_field(name=ln[:256], value=lv, inline=True)
            embed.add_field(name=rn[:256], value=rv, inline=True)
        else:
            for name, value in fields:
                embed.add_field(name=name[:256], value=str(value)[:1024], inline=False)

        embed.set_footer(text=footer, icon_url=avatar)

        self.embeds = []
        if self.banner_url:
            self.embeds.append(discord.Embed(color=BRAND_COLOR).set_image(url=self.banner_url))
        self.embeds.append(embed)

        # Navigation buttons + dropdowns
        is_first = self.index == 0
        is_last = self.index >= len(self.pages) - 1

        homeB = discord.ui.Button(label="", emoji=REWIND, style=discord.ButtonStyle.secondary, disabled=is_first, row=0)
        backB = discord.ui.Button(label="", emoji=PREVIOUS, style=discord.ButtonStyle.secondary, disabled=is_first, row=0)
        quitB = discord.ui.Button(label="", emoji=DELETE, style=discord.ButtonStyle.danger, row=0)
        nextB = discord.ui.Button(label="", emoji=NEXT, style=discord.ButtonStyle.secondary, disabled=is_last, row=0)
        lastB = discord.ui.Button(label="", emoji=FORWARD, style=discord.ButtonStyle.secondary, disabled=is_last, row=0)

        homeB.callback = self._home_cb
        backB.callback = self._back_cb
        quitB.callback = self._quit_cb
        nextB.callback = self._next_cb
        lastB.callback = self._last_cb
        for b in (homeB, backB, quitB, nextB, lastB):
            self.add_item(b)

        if self.ui == 2:
            mid = len(self.options) // 2
            o1, o2 = self.options[:mid], self.options[mid:]
            if o1:
                d = Dropdown(ctx=self.ctx, options=o1, placeholder="Main Commands"); d.row = 1
                self.add_item(d)
            if o2:
                d = Dropdown(ctx=self.ctx, options=o2, placeholder="Extra Commands"); d.row = 2
                self.add_item(d)
        else:
            self.add_item(Dropdown(ctx=self.ctx, options=self.options))

    async def _check(self, interaction):
        if interaction.user != self.ctx.author:
            await interaction.response.send_message("You must run this command to interact with it.", ephemeral=True)
            return False
        return True

    async def _home_cb(self, interaction):
        if await self._check(interaction):
            await self.set_page(0, interaction)

    async def _back_cb(self, interaction):
        if await self._check(interaction):
            await self.set_page(self.index - 1 if self.index > 0 else len(self.pages) - 1, interaction)

    async def _quit_cb(self, interaction):
        if await self._check(interaction):
            await interaction.response.defer()
            await interaction.delete_original_response()

    async def _next_cb(self, interaction):
        if await self._check(interaction):
            await self.set_page(self.index + 1 if self.index < len(self.pages) - 1 else 0, interaction)

    async def _last_cb(self, interaction):
        if await self._check(interaction):
            await self.set_page(len(self.pages) - 1, interaction)

    def find_index_from_select(self, value):
        if value in self.label_index:
            return self.label_index[value]
        for label, idx in self.label_index.items():
            if value.startswith(label + " "):
                return idx
        return 0

    def get_cogs(self):
        return list(self.mapping.keys())

    # --------------------------------------------------------------- pages
    def _cog_blocks(self, cog, label):
        """Text blocks for one cog.

        * stub cogs (``__Group__`` commands whose docstring is a chip list) keep
          their chip list under an underlined heading;
        * real cogs list every command as ``➜ `prefix command``` + description,
          grouped under an underlined heading per command group."""
        prefix = getattr(self.ctx, "clean_prefix", None) or self.ctx.prefix or ""
        blocks = []
        groups = {}          # root command name -> [(qualified_name, description)]
        order = []
        seen = set()

        for command in cog.walk_commands():
            if command.hidden:
                continue
            name = command.qualified_name
            if name in seen:
                continue
            seen.add(name)

            if name.startswith("__") and name.endswith("__"):
                body = (command.help or "").strip()
                if len(body) > BLOCK_CHAR_BUDGET * 2:
                    body = body[:BLOCK_CHAR_BUDGET * 2].rsplit(" , ", 1)[0]
                if body:
                    blocks.append(f"**__{name.strip('_')}__**\n{body}")
                continue

            root = command.root_parent.qualified_name if command.root_parent else name
            if root not in groups:
                groups[root] = []
                order.append(root)
            groups[root].append((name, _short_desc(command)))

        # single standalone commands share one heading named after the cog
        singles = [r for r in order if len(groups[r]) == 1]
        multi = [r for r in order if len(groups[r]) > 1]

        def render(heading, entries):
            chips = [f"`{qname}`" for qname, _ in sorted(entries, key=lambda e: e[0])]
            chunks = _chunk_lines([" , ".join(chips)] if len(" , ".join(chips)) <= BLOCK_CHAR_BUDGET
                                  else _chip_chunks(chips))
            return [f"**__{heading}__**\n{c}" if i == 0 else c for i, c in enumerate(chunks)]

        if singles:
            entries = [e for r in singles for e in groups[r]]
            blocks.extend(render(label, entries))
        for root in multi:
            blocks.extend(render(root.title(), groups[root]))
        return blocks

    def gen_pages(self, homeembed):
        options, pages = [], []
        used_labels = set()

        def add_pages(title, blocks):
            """Pack blocks into pages without breaking the 4000 char / 40 component caps."""
            packed, cur, size = [], [], 0
            for b in blocks:
                if cur and (size + len(b) > PAGE_CHAR_BUDGET or len(cur) >= PAGE_BLOCK_BUDGET):
                    packed.append(cur)
                    cur, size = [], 0
                cur.append(b)
                size += len(b)
            if cur or not packed:
                packed.append(cur)
            for i, chunk in enumerate(packed):
                t = title if len(packed) == 1 else f"{title} ({i + 1}/{len(packed)})"
                pages.append({'title': t, 'description': '', 'fields': [], 'blocks': chunk, 'footer': None})
            return len(pages) - len(packed)   # index of first page

        options.append(discord.SelectOption(label="Home", emoji=HOME, description="Main help page"))
        self.label_index["Home"] = 0

        if hasattr(homeembed, '_title'):
            home_page = {
                'title': homeembed._title or '',
                'description': homeembed._description or '',
                'fields': list(homeembed._fields)[:10] if hasattr(homeembed, '_fields') else [],
                'blocks': [],
                'footer': None,
            }
        else:
            home_page = {
                'title': getattr(homeembed, 'title', '') or '',
                'description': getattr(homeembed, 'description', '') or '',
                'fields': [(f.name, f.value) for f in homeembed.fields][:10] if getattr(homeembed, 'fields', None) else [],
                'blocks': [],
                'footer': None,
            }
        pages.append(home_page)
        used_labels.add("Home")

        for cog in self.get_cogs():
            if cog.__class__.__name__ == "Roleplay":
                continue
            if "help_custom" not in dir(cog):
                continue
            emoji, label, description = cog.help_custom()
            original_label = label
            counter = 1
            while label in used_labels:
                label = f"{original_label} {counter}"
                counter += 1
            used_labels.add(label)
            options.append(discord.SelectOption(label=label, emoji=emoji, description=description))

            blocks = self._cog_blocks(cog, original_label)
            if not blocks:
                blocks = ["No commands available."]
            self.label_index[label] = add_pages(f"{emoji} {original_label}", blocks)

        return options, pages, len(pages)

    async def set_page(self, page, interaction):
        self.index = page
        self.current_page = page
        self._rebuild()
        await interaction.response.edit_message(embeds=self.embeds, view=self)