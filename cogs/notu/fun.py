import discord
from utils.emoji import ZROCKET
from discord.ext import commands


class _fun(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    """Fun commands"""
  
    def help_custom(self):
		      emoji = ZROCKET
		      label = "Fun Commands"
		      description = "Show you Commands of Fun"
		      return emoji, label, description

    @commands.group()
    async def __Fun__(self, ctx: commands.Context):
        """`/imagine` , `ship` , `hinglish` , `hug` , `kiss` , `pat` , `slap` , `tickle` , `cuddle` , `lick` , `nom` , `poke` , `stare` , `highfive` , `bite` , `hello` , `punch` , `handholding` , `kill` , `hold` , `wave` , `boop` , `snuggle` , `bully` , `coinflip` , `dice` , `8ball` , `truth` , `dare` , `cute` , `mydog` , `roast` , `iq` , `dumb` , `simprate` , `toxic` , `intelligence` , `genius` , `brainrate` , `howhot` , `nitro`"""