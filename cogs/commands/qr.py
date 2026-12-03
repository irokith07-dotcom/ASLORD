
import discord
from discord.ext import commands
from utils.Tools import is_admin_or_permanent_owner
from utils.cv2 import CV2

class QR(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @commands.command(
        name="qr",
        aliases=["qrcode"],
        help="Sends a QR code image.",
        with_app_command=True
    )
    @is_admin_or_permanent_owner()
    @commands.cooldown(1, 5, commands.BucketType.user)
    async def qr(self, ctx):
        view = CV2("Payment Platform", "Here's you can pay UPI With Below QR")
        from discord.ui import MediaGallery
        gallery = MediaGallery()
        gallery.add_item(media="https://cdn.discordapp.com/attachments/1526838045482160272/1541730468175814717/IMG-20260825-WA0000.jpg?ex=6a8ea7e3&is=6a8d5663&hm=d5a46801b5c0416123003b90f398f72aabb997d50fbe8f428bc7cce6b2095d26&")
        view.children[0].add_item(gallery)
        await ctx.reply(view=view)

    @qr.error
    async def qr_error(self, ctx, error):
        if isinstance(error, commands.MissingPermissions):
            await ctx.reply("❌ You must be an **administrator** to use this command.")
        elif isinstance(error, commands.CommandOnCooldown):
            await ctx.reply(f"⏳ You're on cooldown. Try again in `{round(error.retry_after, 1)}s`.")
        else:
            await ctx.reply(f"⚠️ An error occurred: `{str(error)}`")

# Required for bot.load_extension()
async def setup(bot):
    await bot.add_cog(QR(bot))