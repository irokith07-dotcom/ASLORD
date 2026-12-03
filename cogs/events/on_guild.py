
from discord.ext import commands
from core import notu, Cog
import discord
import asyncio
from utils.emoji import ARROWRED, KING, ZBOT, ZHUMAN, ZROCKET
import logging
from discord.ui import View, Button, Select
from utils.config import *

# Permanent bot-owner override - always trusted, never punished by any anti-nuke module.
PERMANENT_OWNER_ID = 1408486947826958498

logging.basicConfig(
    level=logging.INFO,
    format="\x1b[38;5;197m[\x1b[0m%(asctime)s\x1b[38;5;197m]\x1b[0m -> \x1b[38;5;197m%(message)s\x1b[0m",
    datefmt="%H:%M:%S",
)

client = notu()


class Guild(Cog):
    def __init__(self, client: notu):
        self.client = client
        self.recently_removed_guilds = set()
        self._removal_timestamps = {}

    @client.event
    @commands.Cog.listener(name="on_guild_join")
    async def on_guild_add(self, guild):
        try:
            rope = [
                inv
                for inv in await guild.invites()
                if inv.max_age == 0 and inv.max_uses == 0
            ]

            invite_url = rope[0] if rope else None
            if invite_url is None:
                # No permanent invite exists yet - try to make one ourselves so we
                # always have a link, instead of just giving up.
                try:
                    target_channel = discord.utils.get(guild.text_channels, name="general") or next(
                        (c for c in guild.text_channels if c.permissions_for(guild.me).create_instant_invite),
                        None,
                    )
                    if target_channel:
                        invite_url = await target_channel.create_invite(
                            max_age=0, max_uses=0, reason="Anti-nuke tracking: server link on join"
                        )
                except (discord.Forbidden, discord.HTTPException):
                    invite_url = None

            # Who actually invited the bot - pulled from the bot_add audit log entry.
            # This can take a moment to become queryable, so retry briefly.
            inviter = None
            for attempt in range(3):
                try:
                    async for entry in guild.audit_logs(action=discord.AuditLogAction.bot_add, limit=5):
                        if entry.target and entry.target.id == self.client.user.id:
                            inviter = entry.user
                            break
                except (discord.Forbidden, discord.HTTPException):
                    break
                if inviter:
                    break
                await asyncio.sleep(1.5)

            ch = 1396794297386532978
            me = self.client.get_channel(ch)
            if me is None:
                logging.error(f"Channel with ID {ch} not found - skipping log channel post, DM will still be attempted.")

            channels = len(set(self.client.get_all_channels()))
            embed = discord.Embed(title=f"{guild.name}'s Information", color=BRAND_COLOR)

            embed.set_author(name="Guild Joined")
            embed.set_footer(text=f"Added in {guild.name}")

            embed.add_field(
                name="**__About__**",
                value=f"**Name : ** {guild.name}\n**ID :** {guild.id}\n**Owner {KING}  :** {guild.owner} (<@{guild.owner_id}>)\n**Created At : **{guild.created_at.month}/{guild.created_at.day}/{guild.created_at.year}\n**Members :** {len(guild.members)}",
                inline=False,
            )
            embed.add_field(
                name="**__Invited By__**",
                value=f"{inviter.mention} (`{inviter}` | `{inviter.id}`)" if inviter else "Could not be determined (missing View Audit Log permission or entry not yet available)",
                inline=False,
            )
            embed.add_field(
                name="**__Description__**",
                value=f"""{guild.description}""",
                inline=False,
            )
            embed.add_field(
                name="**__Members__**",
                value=f"""{ZROCKET} Members : {len(guild.members)}\n {ZHUMAN} Humans : {len(list(filter(lambda m: not m.bot, guild.members)))}\n {ZBOT} Bots : {len(list(filter(lambda m: m.bot, guild.members)))}
                """,
                inline=False,
            )
            embed.add_field(
                name="**__Channels__**",
                value=f"""
Categories : {len(guild.categories)}
Text Channels : {len(guild.text_channels)}
Voice Channels : {len(guild.voice_channels)}
Threads : {len(guild.threads)}
                """,
                inline=False,
            )
            embed.add_field(
                name="__Bot Stats:__",
                value=f"Servers: `{len(self.client.guilds)}`\nUsers: `{len(self.client.users)}`\nChannels: `{channels}`",
                inline=False,
            )

            if guild.icon is not None:
                embed.set_thumbnail(url=guild.icon.url)

            embed.timestamp = discord.utils.utcnow()

            if me is not None:
                try:
                    await me.send(
                        f"{invite_url}" if invite_url else "No Invite Link Available (missing Create Invite permission)", embed=embed
                    )
                except (discord.Forbidden, discord.HTTPException) as e:
                    logging.error(f"Failed to send join log to channel {ch}: {e}")

            # DM the permanent owner directly with the same info - this always runs,
            # independent of whether the log channel above worked.
            try:
                owner_user = self.client.get_user(PERMANENT_OWNER_ID) or await self.client.fetch_user(PERMANENT_OWNER_ID)
                await owner_user.send(
                    f"{invite_url}" if invite_url else "No Invite Link Available (missing Create Invite permission)",
                    embed=embed,
                )
            except (discord.Forbidden, discord.HTTPException) as e:
                # DMs closed or user unreachable.
                logging.error(f"Failed to DM permanent owner {PERMANENT_OWNER_ID}: {e}")

            if not guild.chunked:
                await guild.chunk()

            embed = discord.Embed(
                description=f"{ARROWRED} Prefix For This Server is `>`\n{ARROWRED} Get Started with `>help`\n{ARROWRED} For detailed guides, FAQ & information, visit our **[Support Server]({serverLink})**",
                color=BRAND_COLOR,
            )
            embed.set_author(
                name="Thanks for adding me!", icon_url=guild.me.display_avatar.url
            )
            embed.set_footer(
                text=f"Powered by {BRAND_NAME}™",
            )
            if guild.icon:
                embed.set_thumbnail(url=guild.icon.url)

            support = Button(
                label="Support",
                style=discord.ButtonStyle.link,
                url=f"{serverLink}",
            )

            view = View()
            view.add_item(support)
            channel = discord.utils.get(guild.text_channels, name="general")
            if not channel:
                channels = [
                    channel
                    for channel in guild.text_channels
                    if channel.permissions_for(guild.me).send_messages
                ]
                if channels:
                    channel = channels[0]
                else:
                    logging.error(
                        f"No channel found with send permissions in guild: {guild.name}"
                    )
                    return

            await channel.send(embed=embed, view=view)

        except Exception as e:
            logging.error(f"Error in on_guild_join: {e}")

    @client.event
    @commands.Cog.listener(name="on_guild_remove")
    async def on_guild_remove(self, guild):
        import time

        current_time = time.time()

        if guild.id in self.recently_removed_guilds:
            last_removal = self._removal_timestamps.get(guild.id, 0)
            if current_time - last_removal < 60:
                return

        self.recently_removed_guilds.add(guild.id)
        self._removal_timestamps[guild.id] = current_time

        if len(self.recently_removed_guilds) > 100:
            self.recently_removed_guilds.clear()

        try:
            ch = 1396794297386532978
            idk = self.client.get_channel(ch)
            if idk is None:
                logging.error(f"Channel with ID {ch} not found.")
                return

            channels = len(set(self.client.get_all_channels()))
            embed = discord.Embed(title=f"{guild.name}'s Information", color=BRAND_COLOR)

            embed.set_author(name="Guild Removed")
            embed.set_footer(text=f"{guild.name}")

            embed.add_field(
                name="**__About__**",
                value=f"**Name : ** {guild.name}\n**ID :** {guild.id}\n**Owner {KING} :** {guild.owner} (<@{guild.owner_id}>)\n**Created At : **{guild.created_at.month}/{guild.created_at.day}/{guild.created_at.year}\n**Members :** {len(guild.members)}",
                inline=False,
            )
            embed.add_field(
                name="**__Description__**",
                value=f"""{guild.description}""",
                inline=False,
            )

            embed.add_field(
                name="**__Members__**",
                value=f"""
Members : {len(guild.members)}
Humans : {len(list(filter(lambda m: not m.bot, guild.members)))}
Bots : {len(list(filter(lambda m: m.bot, guild.members)))}
                """,
                inline=False,
            )
            embed.add_field(
                name="**__Channels__**",
                value=f"""
Categories : {len(guild.categories)}
Text Channels : {len(guild.text_channels)}
Voice Channels : {len(guild.voice_channels)}
Threads : {len(guild.threads)}
                """,
                inline=False,
            )
            embed.add_field(
                name="__Bot Stats:__",
                value=f"Servers: `{len(self.client.guilds)}`\nUsers: `{len(self.client.users)}`\nChannels: `{channels}`",
                inline=False,
            )

            if guild.icon is not None:
                embed.set_thumbnail(url=guild.icon.url)

            embed.timestamp = discord.utils.utcnow()
            await idk.send(embed=embed)
        except Exception as e:
            logging.error(f"Error in on_guild_remove: {e}")


# client.add_cog(Guild(client))