import discord
from utils.emoji import TICK
from discord.ext import commands
import aiosqlite
import asyncio
import logging
from datetime import timedelta
from utils.config import BRAND_COLOR

logger = logging.getLogger("automod.antispam")

class AntiSpam(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.spam_threshold = 5
        self.mute_duration = 12 * 60
        self.recent_messages = {}
        self.flagged_until = {}
 
    async def get_message_config(self, guild_id):
        """Single connection, all checks in one round trip - previously each
        check opened its own sqlite connection sequentially, adding latency
        to every message the bot has to evaluate."""
        async with aiosqlite.connect("db/automod.db") as db:
            cursor = await db.execute("SELECT enabled FROM automod WHERE guild_id = ?", (guild_id,))
            enabled_row = await cursor.fetchone()

            cursor = await db.execute("SELECT punishment FROM automod_punishments WHERE guild_id = ? AND event = 'Anti spam'", (guild_id,))
            punishment_row = await cursor.fetchone()

            cursor = await db.execute("SELECT id FROM automod_ignored WHERE guild_id = ? AND type = 'channel'", (guild_id,))
            ignored_channels = [row[0] for row in await cursor.fetchall()]

            cursor = await db.execute("SELECT id FROM automod_ignored WHERE guild_id = ? AND type = 'role'", (guild_id,))
            ignored_roles = [row[0] for row in await cursor.fetchall()]

        return {
            "automod_enabled": enabled_row is not None and enabled_row[0] == 1,
            "anti_spam_enabled": punishment_row is not None,
            "punishment": punishment_row[0] if punishment_row else None,
            "ignored_channels": ignored_channels,
            "ignored_roles": ignored_roles,
        }
 
    async def log_action(self, guild, user, channel, action, reason):
        async with aiosqlite.connect("db/automod.db") as db:
            cursor = await db.execute("SELECT log_channel FROM automod_logging WHERE guild_id = ?", (guild.id,))
            log_channel_id = await cursor.fetchone()
 
        if log_channel_id and log_channel_id[0]:
            log_channel = guild.get_channel(log_channel_id[0])
            if log_channel:
                embed = discord.Embed(title="Automod Log: Anti-Spam", color=BRAND_COLOR)
                embed.add_field(name="User", value=user.mention, inline=False)
                embed.add_field(name="Action", value=action, inline=False)
                embed.add_field(name="Channel", value=channel.mention, inline=False)
                embed.add_field(name="Reason", value=reason, inline=False)
                embed.set_footer(text=f"User ID: {user.id}")
                avatar_url = user.avatar.url if user.avatar else user.default_avatar.url
                embed.set_thumbnail(url=avatar_url)
                embed.timestamp=discord.utils.utcnow()
                await log_channel.send(embed=embed)
 
    @commands.Cog.listener()
    async def on_message(self, message):
        if message.author.id == self.bot.user.id or message.guild is None:
            return
 
        guild = message.guild
        user = message.author
        channel = message.channel
        guild_id = guild.id
 
        if user == guild.owner or user == self.bot.user:
            return
 
        # If this user is already flagged, silently delete anything more they send
        # for a short cooldown, instead of letting the flood pile up again -
        # skip the DB round trip entirely for this common fast-path case.
        flag_key = (guild_id, user.id)
        flagged_until = self.flagged_until.get(flag_key)
        if flagged_until and message.created_at.timestamp() < flagged_until:
            try:
                await message.delete()
            except (discord.Forbidden, discord.HTTPException, discord.NotFound):
                pass
            return

        config = await self.get_message_config(guild_id)
        if not config["automod_enabled"] or not config["anti_spam_enabled"]:
            return

        if channel.id in config["ignored_channels"]:
            return

        # message.author can come through as a plain discord.User (no .roles)
        # instead of a Member when it isn't cached - notably for other bots'
        # accounts, which no longer get an automatic pass now that the bot-
        # exemption above was narrowed. Fall back to an empty role list
        # rather than crashing the whole listener.
        user_roles = getattr(user, "roles", None)
        if user_roles is None:
            member = guild.get_member(user.id)
            user_roles = member.roles if member else []

        if any(role.id in config["ignored_roles"] for role in user_roles):
            return
 
        current_time = message.created_at.timestamp()
        # Track per (guild, user) - was keyed by user.id alone before, which
        # merged a user's message counts across every guild they're in.
        msg_key = (guild_id, user.id)
        user_messages = self.recent_messages.get(msg_key, [])
        user_messages = [(t, m) for t, m in user_messages if current_time - t < 10]
        user_messages.append((current_time, message))
        self.recent_messages[msg_key] = user_messages
        logger.info(f"[AntiSpam] {user.id} in guild {guild_id}: {len(user_messages)}/{self.spam_threshold+1} messages in last 10s")
 
        if len(user_messages) > self.spam_threshold:
            logger.info(f"[AntiSpam] TRIGGERED for {user.id} in guild {guild_id} ({len(user_messages)} messages)")
            punishment = config["punishment"] or "Mute"
            action_taken = None
            reason = "Spamming"
 
            # Wipe the flood: bulk-delete what we can, then delete the rest one by one.
            flood_messages = [m for _, m in user_messages]
            self.recent_messages[msg_key] = []
            self.flagged_until[flag_key] = current_time + 10
 
            try:
                bulk_deletable = [m for m in flood_messages if (discord.utils.utcnow() - m.created_at).days < 14]
                if len(bulk_deletable) > 1:
                    await channel.delete_messages(bulk_deletable)
                else:
                    for m in flood_messages:
                        try:
                            await m.delete()
                        except (discord.Forbidden, discord.HTTPException, discord.NotFound):
                            pass
            except (discord.Forbidden, discord.HTTPException) as e:
                logger.info(f"[AntiSpam] bulk delete failed ({e}), falling back to one-by-one")
                for m in flood_messages:
                    try:
                        await m.delete()
                    except (discord.Forbidden, discord.HTTPException, discord.NotFound):
                        pass
 
            try:
                if punishment in ("Mute", "Kick"):
                    # Mute (timeout) and Kick both require a real discord.Member,
                    # not a plain discord.User - .edit()/.kick() don't exist on
                    # User. message.author can still be a User here even after
                    # the .roles fallback above, so resolve/fetch a Member
                    # before attempting either punishment.
                    member = guild.get_member(user.id)
                    if member is None:
                        try:
                            member = await guild.fetch_member(user.id)
                        except discord.NotFound:
                            member = None

                    if member is None:
                        logger.info(f"[AntiSpam] SKIPPED: {user.id} in guild {guild_id} is no longer a member, can't {punishment.lower()}")
                    elif punishment == "Mute":
                        timeout_duration = discord.utils.utcnow() + timedelta(minutes=12)
                        await member.edit(timed_out_until=timeout_duration, reason="Spamming")
                        action_taken = "Muted for 12 minutes"
                    else:
                        await member.kick(reason="Spamming")
                        action_taken = "Kicked"
                elif punishment == "Ban":
                    # Ban works directly on a User (or bare ID) via guild.ban(),
                    # unlike Mute/Kick above - no Member resolution needed.
                    await guild.ban(user, reason="Spamming")
                    action_taken = "Banned"
 
                if action_taken is None:
                    # member left the guild before we could Mute/Kick - flood
                    # was still cleaned up above, just nothing left to punish.
                    pass
                else:
                    logger.info(f"[AntiSpam] SUCCESS: {action_taken} applied to {user.id} in guild {guild_id}")

                    simple_embed = discord.Embed(title="Automod Anti-Spam", color=BRAND_COLOR)
                    simple_embed.description = f"{TICK} | {user.mention} has been successfully **{action_taken}** for **Spamming.**"

                    simple_embed.set_footer(text="Use the “automod logging” command to get automod logs if it is not enabled.", icon_url=self.bot.user.avatar.url)
                    await channel.send(embed=simple_embed, delete_after=30)

                    await self.log_action(guild, user, channel, action_taken, reason)
 
            except discord.Forbidden:
                logger.info(f"[AntiSpam] FAILED (Forbidden): could not {punishment.lower()} {user.id} in guild {guild_id} - check bot permissions/role hierarchy")
            except discord.HTTPException as e:
                logger.info(f"[AntiSpam] FAILED (HTTPException {e.status}): {e.text}")
            except Exception as e:
                logger.info(f"[AntiSpam] FAILED (unexpected): {e}")
 
    @commands.Cog.listener()
    async def on_rate_limit(self, message):
        await asyncio.sleep(10)