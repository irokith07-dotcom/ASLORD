import discord 
from utils.emoji import CROSS, TICK, ZWARNING, LEVEL_UP
from utils.text_safety import safe_text
from discord import app_commands 
from discord.ext import commands 
import aiosqlite 
import asyncio 
import json 
import re 
import random 
import math 
from datetime import datetime, timezone, timedelta 
from typing import Optional, Dict, List, Tuple 

try :
    from PIL import Image, ImageDraw, ImageFont, ImageFilter, ImageEnhance 
    PIL_AVAILABLE = True 
except ImportError :
    PIL_AVAILABLE = False 

import io 
import os 
import requests 
import logging 


logger = logging.getLogger('discord')


def utc_to_local(dt: datetime) -> datetime:
    return dt.replace(tzinfo=timezone.utc)

def format_number(num: int) -> str:
    """Format numbers with commas for better readability"""
    return f"{num:,}"

def calculate_level_from_xp(xp: int) -> int:
    """Calculate level from XP using standard formula"""
    if xp < 0:
        return 0 
    return int(math.sqrt(xp / 100))

def calculate_xp_for_level(level: int) -> int:
    """Calculate XP required for a specific level"""
    return level * level * 100 

def get_level_progress(xp: int) -> tuple:
    """Get current level, XP for current level, and XP for next level"""
    current_level = calculate_level_from_xp(xp)
    current_level_xp = calculate_xp_for_level(current_level)
    next_level_xp = calculate_xp_for_level(current_level + 1)
    progress = xp - current_level_xp 
    needed = next_level_xp - current_level_xp 
    return current_level, progress, needed 

def get_progress_bar(current: int, total: int, length: int = 10) -> str:
    """Create a visual progress bar"""
    if total == 0:
        return "▱" * length 
    filled = int((current / total) * length)
    return "▰" * filled + "▱" * (length - filled)

def validate_hex_color(color: str) -> bool:
    """Validate hex color format"""
    if not color.startswith('#'):
        return False 
    return bool(re.match(r'^#(?:[0-9a-fA-F]{3}){1,2}$', color))

def hex_to_int(hex_color: str) -> int:
    """Convert hex color to integer"""
    try:
        if not hex_color.startswith('#'):
            hex_color = '#' + hex_color 
        return int(hex_color.lstrip('#'), 16)
    except (ValueError, TypeError):
        return 0x9333EA 

class PlaceholdersView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=60)

    @discord.ui.button(label="Show Placeholders", style=discord.ButtonStyle.secondary, emoji="📝")
    async def show_placeholders(self, interaction: discord.Interaction, button: discord.ui.Button):
        embed = discord.Embed(
            title="📝 Available Placeholders",
            description="**You can use these placeholders in your level up message:**\n\n"
            "`{user}` - Mentions the user (@username)\n"
            "`{username}` - User's display name\n"
            "`{level}` - The new level reached\n"
            "`{server}` - Server name\n\n"
            "**Example:**\n"
            "`Congratulations {user}! You've reached level {level} in {server}!`",
            color=0x9333EA,
            timestamp=datetime.now(timezone.utc)
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

class LevelConfigModal(discord.ui.Modal, title="Leveling System Configuration"):
    def __init__(self, cog, current_settings):
        super().__init__()
        self.cog = cog 

        self.xp_per_message = discord.ui.TextInput(
            label="XP per Message",
            placeholder="Amount of XP per message (default: 20)",
            default=str(current_settings.get('xp_per_message', 20)),
            required=True,
            max_length=3 
        )

        self.level_up_message = discord.ui.TextInput(
            label="Level Up Message",
            placeholder="Use {user}, {level}, {username}, {server} as placeholders",
            default=current_settings.get('level_message', 'Congratulations {user}! You have reached level {level}!'),
            required=True,
            style=discord.TextStyle.paragraph,
            max_length=2000 
        )

        current_color = current_settings.get('embed_color', '#000000')
        if isinstance(current_color, int):
            current_color = f"#{current_color:06x}"
        elif not isinstance(current_color, str):
            current_color = '#000000'

        if not current_color.startswith('#'):
            current_color = '#000000'

        self.embed_color = discord.ui.TextInput(
            label="Embed Color (Hex)",
            placeholder="#FF0000",
            default=current_color,
            required=True,
            max_length=7 
        )

        self.level_up_image = discord.ui.TextInput(
            label="Level Up Image URL (Optional)",
            placeholder="Direct image URL for level up embeds",
            default=current_settings.get('level_image', ''),
            required=False,
            max_length=500 
        )

        self.thumbnail_enabled = discord.ui.TextInput(
            label="Show User Avatar Thumbnail (true/false)",
            placeholder="true or false",
            default=str(current_settings.get('thumbnail_enabled', True)).lower(),
            required=True,
            max_length=5 
        )

        self.add_item(self.xp_per_message)
        self.add_item(self.level_up_message)
        self.add_item(self.embed_color)
        self.add_item(self.level_up_image)
        self.add_item(self.thumbnail_enabled)

    async def on_submit(self, interaction: discord.Interaction):
        try:
            if not interaction or not hasattr(interaction, 'response'):
                logger.error("Invalid interaction object in LevelConfigModal")
                return 

            await interaction.response.defer(ephemeral=True)

            try:
                xp_value = int(self.xp_per_message.value)
                if xp_value < 1 or xp_value > 999:
                    raise ValueError("XP per message must be between 1 and 999")
            except ValueError as ve:
                logger.error(f"XP validation error: {ve}")
                await interaction.followup.send(f"{CROSS} Invalid XP per message value! Must be between 1 and 999.", ephemeral=True)
                return 

            color_value = self.embed_color.value.strip()
            if not color_value.startswith('#'):
                color_value = '#' + color_value 

            if not validate_hex_color(color_value):
                await interaction.followup.send(f"{CROSS} Invalid hex color format! Use format like #FF0000", ephemeral=True)
                return 

            thumbnail_bool = self.thumbnail_enabled.value.lower() in ['true', 'yes', '1', 'on']

            try:
                embed_color_int = hex_to_int(color_value)
            except Exception as e:
                logger.error(f"Color conversion error: {e}")
                embed_color_int = 0 

            image_value = self.level_up_image.value.strip() if self.level_up_image.value and self.level_up_image.value.strip() else None 

            try:
                async with aiosqlite.connect("db/leveling.db") as db:
                    async with db.execute("SELECT guild_id FROM leveling_settings WHERE guild_id = ?", (interaction.guild.id,)) as cursor:
                        exists = await cursor.fetchone()

                    if exists:
                        await db.execute("""
                            UPDATE leveling_settings 
                            SET enabled = ?, xp_per_message = ?, level_message = ?, embed_color = ?, 
                                level_image = ?, thumbnail_enabled = ?
                            WHERE guild_id = ?
                        """, (
                            1,
                            xp_value,
                            self.level_up_message.value,
                            embed_color_int,
                            image_value,
                            1 if thumbnail_bool else 0,
                            interaction.guild.id 
                        ))
                        logger.info(f"Updated settings for guild {interaction.guild.id}")
                    else:
                        await db.execute("""
                            INSERT INTO leveling_settings 
                            (guild_id, enabled, xp_per_message, level_message, embed_color, level_image, thumbnail_enabled,
                             min_xp, max_xp, cooldown_seconds, dm_level_up, channel_id)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """, (
                            interaction.guild.id,
                            1,
                            xp_value,
                            self.level_up_message.value,
                            embed_color_int,
                            image_value,
                            1 if thumbnail_bool else 0,
                            15,
                            25,
                            60,
                            0,
                            None 
                        ))
                        logger.info(f"Created new settings for guild {interaction.guild.id}")

                    await db.commit()
            except Exception as e:
                logger.error(f"Database error in modal submission: {e}")
                return 

            embed = discord.Embed(
                title=f"{TICK} Leveling Configuration Updated",
                description=f"**XP per Message:** {xp_value}\n"
                f"**Level Up Message:** {self.level_up_message.value[:50]}{'...' if len(self.level_up_message.value) > 50 else ''}\n"
                f"**Embed Color:** {color_value}\n"
                f"**Level Up Image:** {'Set' if image_value else 'None'}\n"
                f"**Thumbnail Enabled:** {thumbnail_bool}",
                color=0x9333EA,
                timestamp=datetime.now(timezone.utc)
            )

            view = PlaceholdersView()
            await interaction.followup.send(embed=embed, view=view, ephemeral=True)

        except Exception as e:
            logger.error(f"Critical error in LevelConfigModal: {e}")
            await interaction.followup.send(
                f"{CROSS} An unexpected error occurred: {str(e)}",
                ephemeral=True 
            )

class Leveling(commands.Cog):
    def __init__(self, bot):
        self.bot = bot 
        self.message_cooldowns = {}
        self.last_level_cache = {}
        self.db_path = "db/leveling.db"

    def help_custom(self):
        emoji = LEVEL_UP
        label = "Leveling Commands"
        description = "Shows you the commands of leveling"
        return emoji, label, description 

    @commands.group(name="level", invoke_without_command=True, description="Leveling system")
    async def level(self, ctx):
        """Main leveling command"""
        if ctx.invoked_subcommand is None:
            await ctx.send_help(ctx.command)

    async def cog_load(self):
        """Initialize database tables"""
        try:
            await self.init_database()
        except Exception as e:
            logger.error(f"Error loading Leveling cog: {e}")

    async def init_database(self):
        """Initialize all required database tables"""
        try:
            os.makedirs("db", exist_ok=True)
            async with aiosqlite.connect(self.db_path) as db:
                await db.execute("""
                    CREATE TABLE IF NOT EXISTS user_xp (
                        guild_id INTEGER,
                        user_id INTEGER,
                        xp INTEGER DEFAULT 0,
                        messages INTEGER DEFAULT 0,
                        last_message_time TEXT,
                        PRIMARY KEY (guild_id, user_id)
                    )
                """)
                await db.execute("""
                    CREATE TABLE IF NOT EXISTS leveling_settings (
                        guild_id INTEGER PRIMARY KEY,
                        enabled INTEGER DEFAULT 0,
                        channel_id INTEGER,
                        level_message TEXT DEFAULT 'Congratulations {user}! You have reached level {level}!',
                        embed_color INTEGER DEFAULT 0,
                        level_image TEXT,
                        thumbnail_enabled INTEGER DEFAULT 1,
                        xp_per_message INTEGER DEFAULT 20,
                        min_xp INTEGER DEFAULT 15,
                        max_xp INTEGER DEFAULT 25,
                        cooldown_seconds INTEGER DEFAULT 60,
                        dm_level_up INTEGER DEFAULT 0
                    )
                """)
                await db.execute("""
                    CREATE TABLE IF NOT EXISTS level_rewards (
                        guild_id INTEGER,
                        level INTEGER,
                        role_id INTEGER,
                        remove_previous INTEGER DEFAULT 0,
                        PRIMARY KEY (guild_id, level)
                    )
                """)
                await db.execute("""
                    CREATE TABLE IF NOT EXISTS xp_multipliers (
                        guild_id INTEGER,
                        target_id INTEGER,
                        target_type TEXT,
                        multiplier REAL,
                        PRIMARY KEY (guild_id, target_id, target_type)
                    )
                """)
                await db.execute("""
                    CREATE TABLE IF NOT EXISTS leveling_blacklist (
                        guild_id INTEGER,
                        target_id INTEGER,
                        target_type TEXT,
                        PRIMARY KEY (guild_id, target_id, target_type)
                    )
                """)
                await db.execute("""
                    CREATE TABLE IF NOT EXISTS users (
                        guild_id INTEGER,
                        user_id INTEGER,
                        xp INTEGER DEFAULT 0,
                        level INTEGER DEFAULT 1,
                        PRIMARY KEY (guild_id, user_id)
                    )
                """)
                await db.execute("""
                    CREATE TABLE IF NOT EXISTS level_roles (
                        guild_id INTEGER,
                        level INTEGER,
                        role_id INTEGER,
                        PRIMARY KEY (guild_id, level)
                    )
                """)

                async with db.cursor() as cursor:
                    await cursor.execute("PRAGMA table_info(leveling_blacklist)")
                    columns = [col[1] for col in await cursor.fetchall()]
                    if "target_type" not in columns:
                        await cursor.execute("ALTER TABLE leveling_blacklist ADD COLUMN target_type TEXT")
                        logger.info("Added target_type column to leveling_blacklist table")

                await db.commit()
        except Exception as e:
            logger.error(f"Database initialization error: {e}")

    async def get_guild_settings(self, guild_id: int) -> dict:
        """Get guild leveling settings"""
        max_retries = 5 
        for attempt in range(max_retries):
            try:
                async with aiosqlite.connect(self.db_path) as db:
                    async with db.execute("SELECT * FROM leveling_settings WHERE guild_id = ?", (guild_id,)) as cursor:
                        row = await cursor.fetchone()

                    if not row:
                        async with db.execute("INSERT INTO leveling_settings (guild_id, enabled) VALUES (?, 0)", (guild_id,)) as db2:
                            await db2.commit()
                        return {
                            'enabled': False, 'channel_id': None,
                            'level_message': 'Congratulations {user}! You have reached level {level}!',
                            'embed_color': '#000000', 'level_image': None, 'thumbnail_enabled': True,
                            'xp_per_message': 20, 'min_xp': 15, 'max_xp': 25, 'cooldown_seconds': 60,
                            'dm_level_up': False 
                        }

                    embed_color = row[4] if len(row) > 4 and row[4] is not None else 0 
                    color_hex = f"#{embed_color:06x}" if isinstance(embed_color, int) else '#FF0000'

                    return {
                        'enabled': bool(row[1]) if len(row) > 1 else False,
                        'channel_id': row[2] if len(row) > 2 else None,
                        'level_message': row[3] if len(row) > 3 else 'Congratulations {user}! You have reached level {level}!',
                        'embed_color': color_hex,
                        'level_image': row[5] if len(row) > 5 else None,
                        'thumbnail_enabled': bool(row[6]) if len(row) > 6 else True,
                        'xp_per_message': row[7] if len(row) > 7 else 20,
                        'min_xp': row[8] if len(row) > 8 else 15,
                        'max_xp': row[9] if len(row) > 9 else 25,
                        'cooldown_seconds': row[10] if len(row) > 10 else 60,
                        'dm_level_up': bool(row[11]) if len(row) > 11 else False 
                    }

            except aiosqlite.OperationalError as e:
                if attempt < max_retries - 1:
                    await asyncio.sleep(0.1 * (attempt + 1))
                    continue 
                else:
                    logger.error(f"Database error after {max_retries} attempts: {e}")
                    break 
            except Exception as e:
                logger.error(f"Error getting guild settings: {e}")
                break 

        return {
            'enabled': False, 'channel_id': None,
            'level_message': 'Congratulations {user}! You have reached level {level}!',
            'embed_color': '#000000', 'level_image': None, 'thumbnail_enabled': True,
            'xp_per_message': 20, 'min_xp': 15, 'max_xp': 25, 'cooldown_seconds': 60,
            'dm_level_up': False 
        }

    async def is_blacklisted(self, guild_id: int, user_id: int, channel_id: int) -> bool:
        """Check if user or channel is blacklisted"""
        try:
            async with aiosqlite.connect(self.db_path) as db:
                async with db.cursor() as cursor:
                    await cursor.execute("PRAGMA table_info(leveling_blacklist)")
                    columns = [col[1] for col in await cursor.fetchall()]

                    if "target_type" not in columns:
                        return False 

                async with db.execute(
                    "SELECT 1 FROM leveling_blacklist WHERE guild_id = ? AND target_id = ? AND target_type = 'channel'",
                    (guild_id, channel_id)
                ) as cursor:
                    if await cursor.fetchone():
                        return True 

                guild = self.bot.get_guild(guild_id)
                if guild:
                    member = guild.get_member(user_id)
                    if member:
                        async with db.execute(
                            "SELECT target_id FROM leveling_blacklist WHERE guild_id = ? AND target_type = 'role'",
                            (guild_id,)
                        ) as cursor:
                            blacklisted_roles = [row[0] for row in await cursor.fetchall()]
                            if any(role.id in blacklisted_roles for role in member.roles):
                                return True 
                return False 
        except Exception as e:
            logger.error(f"Error checking blacklist: {e}")
            return False 

    async def get_xp_multiplier(self, guild_id: int, user_id: int, channel_id: int) -> float:
        """Get XP multiplier for user"""
        try:
            guild = self.bot.get_guild(guild_id)
            if not guild:
                return 1.0 

            member = guild.get_member(user_id)
            if not member:
                return 1.0 

            total_multiplier = 1.0 
            async with aiosqlite.connect(self.db_path) as db:
                async with db.execute(
                    "SELECT target_id, multiplier FROM xp_multipliers WHERE guild_id = ? AND target_type = 'role'",
                    (guild_id,)
                ) as cursor:
                    role_multipliers = await cursor.fetchall()

                for role_id, multiplier in role_multipliers:
                    if any(role.id == role_id for role in member.roles):
                        total_multiplier *= multiplier 

                async with db.execute(
                    "SELECT multiplier FROM xp_multipliers WHERE guild_id = ? AND target_id = ? AND target_type = 'channel'",
                    (guild_id, channel_id)
                ) as cursor:
                    channel_mult = await cursor.fetchone()
                    if channel_mult:
                        total_multiplier *= channel_mult[0]

            return total_multiplier 
        except Exception as e:
            logger.error(f"Error getting XP multiplier: {e}")
            return 1.0 

    @commands.Cog.listener()
    async def on_message(self, message):
        """Handle message XP tracking with independent message tracking system"""
        if message.author.bot or not message.guild:
            return 

        guild_id = message.guild.id 
        user_id = message.author.id 
        channel_id = message.channel.id 

        cooldown_key = f"{guild_id}_{user_id}"
        now = datetime.now()

        if cooldown_key in self.message_cooldowns:
            if now < self.message_cooldowns[cooldown_key]:
                return 

        try:
            settings = await self.get_guild_settings(guild_id)
            if not settings.get('enabled', False):
                return 

            if await self.is_blacklisted(guild_id, user_id, channel_id):
                return 

            cooldown_seconds = settings.get('cooldown_seconds', 60)
            self.message_cooldowns[cooldown_key] = now + timedelta(seconds=cooldown_seconds)

            base_xp = settings.get('xp_per_message', 20) or 20
            final_xp = base_xp 

            multiplier = await self.get_xp_multiplier(guild_id, user_id, channel_id)
            if multiplier is None:
                multiplier = 1.0 

            final_xp = int(final_xp * multiplier)

            async with aiosqlite.connect(self.db_path) as db:
                async with db.execute(
                    "SELECT xp, messages FROM user_xp WHERE guild_id = ? AND user_id = ?",
                    (guild_id, user_id)
                ) as cursor:
                    row = await cursor.fetchone()

                if row and len(row) >= 2:
                    current_xp = row[0] if row[0] is not None else 0 
                    current_messages = row[1] if row[1] is not None else 0 
                    old_level = calculate_level_from_xp(current_xp)
                    new_xp = current_xp + final_xp 
                    new_level = calculate_level_from_xp(new_xp)
                    new_messages = current_messages + 1 

                    await db.execute("""
                        UPDATE user_xp 
                        SET xp = ?, messages = ?, last_message_time = ?
                        WHERE guild_id = ? AND user_id = ?
                    """, (new_xp, new_messages, now.isoformat(), guild_id, user_id))
                else:
                    old_level = 0 
                    new_level = calculate_level_from_xp(final_xp)
                    new_messages = 1 
                    new_xp = final_xp

                    await db.execute("""
                        INSERT INTO user_xp (guild_id, user_id, xp, messages, last_message_time)
                        VALUES (?, ?, ?, ?, ?)
                    """, (guild_id, user_id, final_xp, new_messages, now.isoformat()))

                await db.execute("""
                    INSERT OR REPLACE INTO users (guild_id, user_id, xp, level)
                    VALUES (?, ?, ?, ?)
                """, (guild_id, user_id, new_xp, new_level))

                await db.commit()

            if new_level > old_level:
                await self.handle_level_up(message, new_level, settings)

        except Exception as e:
            logger.error(f"Error handling message XP: {e}")

    async def handle_level_up(self, message, new_level, settings):
        """Handle level up notification and rewards"""
        try:
            channel_id = settings.get('channel_id')
            channel = self.bot.get_channel(channel_id) if channel_id else message.channel

            if channel and hasattr(channel, 'permissions_for') and not channel.permissions_for(message.guild.me).send_messages:
                channel = message.channel

            level_message = settings.get('level_message', 'Congratulations {user}! You have reached level {level}!')
            level_message = level_message.replace('{user}', message.author.mention)
            level_message = level_message.replace('{level}', str(new_level))
            level_message = level_message.replace('{username}', message.author.display_name)
            level_message = level_message.replace('{server}', message.guild.name)

            embed = discord.Embed(
                title="🎉 Level Up!",
                description=level_message,
                color=0x9333EA,
                timestamp=datetime.now(timezone.utc)
            )

            if settings.get('thumbnail_enabled', True):
                embed.set_thumbnail(url=message.author.display_avatar.url)

            if settings.get('level_image'):
                embed.set_image(url=settings['level_image'])

            embed.set_footer(text=f"Level {new_level} • {message.guild.name}")

            try:
                await channel.send(embed=embed)
            except Exception as e:
                logger.error(f"Error sending level up message: {e}")

            await self.give_level_rewards(message.guild, message.author, new_level)
            await self.apply_level_roles(message.guild, message.author, new_level)

        except Exception as e:
            logger.error(f"Error handling level up: {e}")

    async def give_level_rewards(self, guild, member, level):
        """Give role rewards for reaching a level"""
        try:
            async with aiosqlite.connect(self.db_path) as db:
                async with db.execute(
                    "SELECT role_id, remove_previous FROM level_rewards WHERE guild_id = ? AND level <= ? ORDER BY level DESC",
                    (guild.id, level)
                ) as cursor:
                    rewards = await cursor.fetchall()

            for role_id, remove_previous in rewards:
                role = guild.get_role(role_id)
                if role and role not in member.roles:
                    await member.add_roles(role, reason=f"Level {level} reward")

                    if remove_previous:
                        async with aiosqlite.connect(self.db_path) as db:
                            async with db.execute(
                                "SELECT role_id FROM level_rewards WHERE guild_id = ? AND level < ?",
                                (guild.id, level)
                            ) as cursor:
                                prev_rewards = await cursor.fetchall()

                        for prev_role_id, in prev_rewards:
                            prev_role = guild.get_role(prev_role_id)
                            if prev_role and prev_role in member.roles:
                                await member.remove_roles(prev_role, reason=f"Upgraded to level {level}")
        except Exception as e:
            logger.error(f"Error giving level rewards: {e}")

    async def apply_level_roles(self, guild, member, level):
        """Apply level roles for reaching a level"""
        try:
            async with aiosqlite.connect(self.db_path) as db:
                async with db.execute(
                    "SELECT role_id FROM level_roles WHERE guild_id = ? AND level <= ? ORDER BY level DESC",
                    (guild.id, level)
                ) as cursor:
                    level_roles = await cursor.fetchall()

            for role_id, in level_roles:
                role = guild.get_role(role_id)
                if role and role not in member.roles:
                    try:
                        await member.add_roles(role, reason=f"Reached level {level}")
                    except Exception as e:
                        logger.error(f"Error adding level role {role_id}: {e}")
        except Exception as e:
            logger.error(f"Error applying level roles: {e}")

    async def get_user_data(self, guild_id: int, user_id: int) -> tuple:
        """Get user XP and level data"""
        try:
            async with aiosqlite.connect(self.db_path) as db:
                async with db.execute(
                    "SELECT xp, messages FROM user_xp WHERE guild_id = ? AND user_id = ?",
                    (guild_id, user_id)
                ) as cursor:
                    row = await cursor.fetchone()
                    if row:
                        xp, messages = row 
                        level = calculate_level_from_xp(xp if xp is not None else 0)
                        return xp if xp is not None else 0, level, messages if messages is not None else 0 
                    return 0, 0, 0 
        except Exception as e:
            logger.error(f"Error getting user data: {e}")
            return 0, 0, 0 

    async def get_user_rank(self, guild_id: int, user_id: int) -> int:
        """Get user's rank in the guild"""
        try:
            async with aiosqlite.connect(self.db_path) as db:
                async with db.execute(
                    "SELECT COUNT(*) + 1 FROM user_xp WHERE guild_id = ? AND xp > (SELECT COALESCE(xp, 0) FROM user_xp WHERE guild_id = ? AND user_id = ?)",
                    (guild_id, guild_id, user_id)
                ) as cursor:
                    rank = (await cursor.fetchone())[0]
                    return rank 
        except Exception as e:
            logger.error(f"Error getting user rank: {e}")
            return 1 

    @level.command(name="rank", description="View your current rank and level")
    async def rank(self, ctx, member: Optional[discord.Member] = None):
        """Display rank card"""
        member = member or ctx.author 
        guild_id = ctx.guild.id 

        try:
            xp, level, messages = await self.get_user_data(guild_id, member.id)
            rank = await self.get_user_rank(guild_id, member.id)
            await ctx.send(f"**{member.display_name}** - Level {level} | XP: {xp:,} | Rank: #{rank}")
        except Exception as e:
            logger.error(f"Error in rank command: {e}")

    @level.command(name="enable", description="Enable the leveling system")
    @commands.has_permissions(administrator=True)
    async def enable(self, ctx):
        try:
            async with aiosqlite.connect(self.db_path) as db:
                await db.execute("INSERT OR REPLACE INTO leveling_settings (guild_id, enabled) VALUES (?, 1)", (ctx.guild.id,))
                await db.commit()
            await ctx.send(f"{TICK} Leveling system enabled!")
        except Exception as e:
            logger.error(f"Error enabling leveling system: {e}")

    @level.command(name="disable", description="Disable the leveling system")
    @commands.has_permissions(administrator=True)
    async def disable(self, ctx):
        try:
            async with aiosqlite.connect(self.db_path) as db:
                await db.execute("INSERT OR REPLACE INTO leveling_settings (guild_id, enabled) VALUES (?, 0)", (ctx.guild.id,))
                await db.commit()
            await ctx.send(f"{CROSS} Leveling system disabled!")
        except Exception as e:
            logger.error(f"Error disabling leveling system: {e}")

    @level.command(name="channel", description="Set the level-up announcement channel")
    @commands.has_permissions(administrator=True)
    async def channel(self, ctx, channel: discord.TextChannel):
        try:
            async with aiosqlite.connect(self.db_path) as db:
                async with db.execute("SELECT guild_id FROM leveling_settings WHERE guild_id = ?", (ctx.guild.id,)) as cursor:
                    result = await cursor.fetchone()

                if result:
                    await db.execute("UPDATE leveling_settings SET channel_id = ? WHERE guild_id = ?", (channel.id, ctx.guild.id))
                else:
                    await db.execute("INSERT INTO leveling_settings (guild_id, channel_id) VALUES (?, ?)", (ctx.guild.id, channel.id))

                await db.commit()

            await ctx.send(f"{TICK} Level-up channel set to {channel.mention}!")
        except Exception as e:
            logger.error(f"Error setting channel: {e}")

async def setup(bot):
    await bot.add_cog(Leveling(bot))
