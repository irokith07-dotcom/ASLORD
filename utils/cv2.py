
"""
Shared CV2 (Component V2) utilities for the bot.
Provides a helper to build Container objects since Container()
does NOT accept positional children arguments — items must be
added via .add_item().
"""

import re
import discord
from discord.ui import LayoutView, TextDisplay, Separator, Container, Section, Thumbnail
from utils.config import BRAND_COLOR
from utils import emoji as EMJ


def build_container(*items, accent_color=None):
    """Build a Container and add items to it via .add_item()."""
    container = Container(accent_color=accent_color)
    for item in items:
        container.add_item(item)
    return container


class CV2(LayoutView):
    """Quick helper: CV2("Title", "section1", "section2", ...)"""
    def __init__(self, title, *sections):
        super().__init__(timeout=None)
        container = build_container(
            TextDisplay(f"**{title}**"),
            *[item for s in sections for item in (Separator(visible=True), TextDisplay(str(s)))]
        )
        self.add_item(container)

def add_action_rows(container, components):
    """Safely adds components to a CV2 container across multiple ActionRows"""
    from discord.ui import ActionRow
    current_row = []
    for item in components:
        if getattr(item, 'type', None) and getattr(item.type, 'value', 0) != 2:
            if current_row:
                container.add_item(ActionRow(*current_row))
                current_row = []
            container.add_item(ActionRow(item))
        else:
            current_row.append(item)
            if len(current_row) == 5:
                container.add_item(ActionRow(*current_row))
                current_row = []
    if current_row:
        container.add_item(ActionRow(*current_row))


# ============================================================================
# BOT-WIDE BRANDING — every CV2Embed (music, np, help, logging, tickets, etc.)
# auto-picks an icon + accent color from its title. Icons only ever come
# from utils/emoji.py — nothing invented here.
# ============================================================================

_CUSTOM_EMOJI_RE = re.compile(r"^\s*(<a?:\w+:\d+>|[\U0001F300-\U0001FAFF\u2600-\u27BF\u2190-\u21FF])")


def _title_already_has_icon(title: str) -> bool:
    """True if the caller already hand-picked an emoji at the start of the title."""
    return bool(_CUSTOM_EMOJI_RE.match(title or ""))


# Title -> icon, checked in order (first substring match wins).
TITLE_ICON_MAP = [
    ("unban", EMJ.ENABLE),
    ("ban", EMJ.ZBAN),
    ("mute", EMJ.MUTE),
    ("unmute", EMJ.ZUNMUTE),
    ("warn", EMJ.WARNING),
    ("kick", EMJ.SWORD),
    ("lock", EMJ.LOCK),
    ("unlock", EMJ.UNLOCK),
    ("ticket", EMJ.TICKET),
    ("music", EMJ.MUSIC),
    ("now playing", EMJ.ICONS_MUSIC),
    ("queue", EMJ.MUSIC),
    ("no prefix", EMJ.ZROCKET),
    ("level up", EMJ.LEVEL_UP),
    ("level", EMJ.STAR),
    ("voice", EMJ.NOTUCONNECTION),
    ("message", EMJ.MESSAGE),
    ("channel", EMJ.ICONS_CHANNEL),
    ("role", EMJ.KING),
    ("member", EMJ.ZPEOPLE),
    ("emoji", EMJ.EMOTE),
    ("reaction", EMJ.STAR),
    ("guild", EMJ.NOTUSYS),
    ("config", EMJ.ZSETTINGS),
    ("logging", EMJ.ZSETTINGS),
    ("export", EMJ.ZCLOUD),
    ("search", EMJ.NOTU_SEARCH),
    ("help", EMJ.NOTU_COMMAND),
    ("error", EMJ.ERROR),
    ("success", EMJ.SUCCESS),
    ("expired", EMJ.TIMER),
    ("reset", EMJ.REFRESH),
    ("added", EMJ.ZPLUS),
    ("removed", EMJ.DELETE),
]
DEFAULT_TITLE_ICON = EMJ.INFO

# Field name -> icon, longest keys are checked first so e.g. "created by"
# wins over the shorter "created".
FIELD_ICON_MAP = {
    "created by": EMJ.ZPLUS,
    "deleted by": EMJ.DELETE,
    "updated by": EMJ.ZWRENCH,
    "banned by": EMJ.ZBAN,
    "unbanned by": EMJ.ENABLE,
    "muted by": EMJ.MUTE,
    "warned by": EMJ.WARNING,
    "added by": EMJ.ZPLUS,
    "requested by": EMJ.ZHUMAN,
    "moderator": EMJ.MANAGER,
    "user mention": EMJ.MENTION,
    "user": EMJ.ZHUMAN,
    "member": EMJ.ZHUMAN,
    "target": EMJ.ZHUMAN,
    "nickname": EMJ.ZHUMAN,
    "action": EMJ.ZARROW,
    "changes": EMJ.ZSETTINGS,
    "reason": EMJ.INFO,
    "duration": EMJ.TIMER,
    "expiry": EMJ.TIMER_ALT1,
    "timestamp": EMJ.TIME,
    "tier": EMJ.PREMIUM,
    "channel": EMJ.ICONS_CHANNEL,
    "category": EMJ.ICONS_CHANNEL,
    "type": EMJ.INDEX,
    "roles": EMJ.KING,
    "server": EMJ.HOME,
    "from": EMJ.REWIND_ALT1,
    "to": EMJ.FORWARD,
    "before": EMJ.REWIND_ALT1,
    "after": EMJ.FORWARD,
}
_FIELD_ICON_KEYS = sorted(FIELD_ICON_MAP, key=len, reverse=True)

# Title -> accent color, checked the same way as TITLE_ICON_MAP.
BRAND_GREEN = 0x2ECC71
BRAND_RED = 0xE74C3C
BRAND_GOLD = 0xF1C40F
TITLE_COLOR_MAP = [
    ("create", BRAND_GREEN),
    ("join", BRAND_GREEN),
    ("unban", BRAND_GREEN),
    ("added", BRAND_GREEN),
    ("enabled", BRAND_GREEN),
    ("success", BRAND_GREEN),
    ("delete", BRAND_RED),
    ("leave", BRAND_RED),
    ("ban", BRAND_RED),
    ("kick", BRAND_RED),
    ("remove", BRAND_RED),
    ("removed", BRAND_RED),
    ("disabled", BRAND_RED),
    ("error", BRAND_RED),
    ("expired", BRAND_RED),
    ("update", BRAND_GOLD),
    ("edit", BRAND_GOLD),
    ("warn", BRAND_GOLD),
    ("reset", BRAND_GOLD),
]


def lookup_title_icon(title: str) -> str:
    if not title or _title_already_has_icon(title):
        return ""
    low = title.lower()
    for key, icon in TITLE_ICON_MAP:
        if key in low:
            return icon
    return DEFAULT_TITLE_ICON


def lookup_title_color(title: str) -> int:
    low = (title or "").lower()
    for key, color in TITLE_COLOR_MAP:
        if key in low:
            return color
    return BRAND_COLOR


def lookup_field_icon(name: str):
    low = (name or "").lower()
    for key in _FIELD_ICON_KEYS:
        if key in low:
            return FIELD_ICON_MAP[key]
    return None


class CV2Embed(CV2):
    """A CV2 container that behaves like a discord.Embed — now with an
    auto-picked icon + accent color per title/field, shared by every cog
    that uses CV2Embed (music, np, help, tickets, logging, ...)."""
    def __init__(self, title="", description="", **kwargs):
        self._title = title
        self._description = description or ""
        self._fields = []
        self._footer = None
        self._thumbnail = None
        self._icon = kwargs.get("icon", lookup_title_icon(title))
        self.color = kwargs.get("color") or lookup_title_color(title)
        super().__init__(title, self._description)
        # Rebuild immediately so the accent color applies from the very
        # first render, not just after the first add_field/set_footer call
        # (the base CV2.__init__ builds a container with no accent color).
        self._rebuild()

    def _rebuild(self):
        self.clear_items()
        sections = [self._description] if self._description else []
        for name, value in self._fields:
            icon = lookup_field_icon(name)
            label = f"{icon} **{name}**" if icon else f"**{name}**"
            sections.append(f"{label}\n{value}")

        if self._footer:
            sections.append(f"-# {EMJ.INFO} {self._footer}")

        items = []
        if self._title:
            heading = f"## {self._icon} {self._title}" if self._icon else f"## {self._title}"
            title_display = TextDisplay(heading)
            if self._thumbnail:
                items.append(Section(title_display, accessory=Thumbnail(media=self._thumbnail)))
            else:
                items.append(title_display)
        elif self._thumbnail:
            # No title text, but a thumbnail was set — keep it visible via
            # an empty section accessory rather than silently dropping it.
            items.append(Section(TextDisplay("\u200b"), accessory=Thumbnail(media=self._thumbnail)))

        for s in sections:
            items.append(Separator(visible=True))
            items.append(TextDisplay(str(s)))

        container = build_container(*items, accent_color=self.color)
        self.add_item(container)

    def add_field(self, name, value, inline=False, **kwargs):
        self._fields.append((name, value))
        self._rebuild()
        return self

    def set_footer(self, text=None, icon_url=None, **kwargs):
        if text:
            self._footer = text
            self._rebuild()
        return self
        
    def set_thumbnail(self, url=None, **kwargs):
        if url:
            self._thumbnail = url
            self._rebuild()
        return self
        
    def set_author(self, name=None, url=None, icon_url=None, **kwargs):
        return self
        
    def set_image(self, url=None, **kwargs):
        return self
        
    def to_dict(self):
        return {"title": self._title, "description": self._description}
