
import os
import asyncio
import logging
from datetime import datetime, timezone

import discord
from discord.ext import commands
from discord import app_commands

# Required Railway environment variables:
# DISCORD_TOKEN, GUILD_ID, CHANNEL_ID, ROLE_ID
# Optional: MESSAGE_WINDOW_SECONDS (default 3)
#           PERMISSION_WAIT_SECONDS (default 1)

TOKEN = os.environ["DISCORD_TOKEN"]
GUILD_ID = int(os.environ["GUILD_ID"])
CHANNEL_ID = int(os.environ["CHANNEL_ID"])
# Put one or more role IDs here, separated by commas.
# Example: ROLE_IDS=111111111111111111,222222222222222222
ROLE_IDS = {
    int(role_id.strip())
    for role_id in os.environ["ROLE_IDS"].split(",")
    if role_id.strip()
}

MESSAGE_WINDOW_SECONDS = float(os.getenv("MESSAGE_WINDOW_SECONDS", "3"))
PERMISSION_WAIT_SECONDS = float(os.getenv("PERMISSION_WAIT_SECONDS", "1"))

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
)
log = logging.getLogger("leak-test")

intents = discord.Intents.default()
intents.guilds = True
intents.members = True

bot = commands.Bot(command_prefix="!", intents=intents)
scan_lock = asyncio.Lock()


def timestamp():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


async def restore_overwrites(channel, original_overwrites):
    await channel.edit(
        overwrites=original_overwrites,
        reason="Restore channel permissions after visibility test",
    )


async def isolate_for_member(channel, member, bot_member, original_overwrites):
    # Start from the original overwrites, retaining unrelated permissions.
    # Deny View Channel to all existing role/member overwrite entries.
    changed = {
        target: discord.PermissionOverwrite.from_pair(*overwrite.pair())
        for target, overwrite in original_overwrites.items()
    }

    everyone = channel.guild.default_role
    if everyone not in changed:
        changed[everyone] = discord.PermissionOverwrite()

    for overwrite in changed.values():
        overwrite.view_channel = False

    # Explicitly allow only the account currently being tested.
    changed[member] = discord.PermissionOverwrite(
        view_channel=True,
        read_message_history=True,
        send_messages=False,
    )

    # Keep the bot able to manage the channel and send/delete the test message.
    changed[bot_member] = discord.PermissionOverwrite(
        view_channel=True,
        read_message_history=True,
        send_messages=True,
        manage_channels=True,
        manage_messages=True,
    )

    await channel.edit(
        overwrites=changed,
        reason=f"Temporary isolated visibility test for member {member.id}",
    )


@bot.event
async def on_ready():
    log.info("Logged in as %s (%s)", bot.user, bot.user.id)

    try:
        guild_obj = discord.Object(id=GUILD_ID)
        bot.tree.copy_global_to(guild=guild_obj)
        synced = await bot.tree.sync(guild=guild_obj)
        log.info("Synced %s guild slash command(s) to %s", len(synced), GUILD_ID)
    except Exception:
        log.exception("Slash-command sync failed")


@bot.tree.command(
    name="runleaktest",
    description="Run the isolated username visibility test",
)
@app_commands.guild_only()
@app_commands.checks.has_permissions(administrator=True)
async def runleaktest(interaction: discord.Interaction):
    if interaction.guild_id != GUILD_ID:
        await interaction.response.send_message(
            "This command is not configured for this server.",
            ephemeral=True,
        )
        return

    if scan_lock.locked():
        await interaction.response.send_message(
            "A scan is already running.",
            ephemeral=True,
        )
        return

    await interaction.response.defer(ephemeral=True)

    async with scan_lock:
        guild = bot.get_guild(GUILD_ID)
        if guild is None:
            await interaction.followup.send("Configured server was not found.")
            return

        channel = guild.get_channel(CHANNEL_ID)
        roles = [guild.get_role(role_id) for role_id in ROLE_IDS]
        missing_role_ids = [
            role_id for role_id, role in zip(ROLE_IDS, roles) if role is None
        ]
        roles = [role for role in roles if role is not None]

        if channel is None or not roles or missing_role_ids:
            await interaction.followup.send(
                "Configured channel or one or more role IDs were not found. "
                "Check CHANNEL_ID and ROLE_IDS in Railway variables."
            )
            return

        bot_member = guild.me
        if bot_member is None:
            await interaction.followup.send("Could not resolve the bot's server member.")
            return

        # Fetch the current member list so role membership is up to date.
        members = [
            member
            async for member in guild.fetch_members(limit=None)
            if any(role in member.roles for role in roles) and not member.bot
        ]

        if not members:
            await interaction.followup.send("No non-bot members currently have that role.")
            return

        # Snapshot channel-level overwrites and restore them in the finally block.
        original_overwrites = dict(channel.overwrites)
        completed = 0
        failed_member = None

        log.info(
            "SCAN START | guild=%s channel=%s roles=%s members=%s",
            guild.id, channel.id, ",".join(str(role.id) for role in roles), len(members),
        )

        try:
            for member in members:
                failed_member = member
                log.info(
                    "TEST START | username=%s display_name=%s user_id=%s",
                    member.name, member.display_name, member.id,
                )

                await isolate_for_member(
                    channel, member, bot_member, original_overwrites
                )

                # Give Discord a moment to propagate the permission change.
                if PERMISSION_WAIT_SECONDS > 0:
                    await asyncio.sleep(PERMISSION_WAIT_SECONDS)

                # Use the account's unique Discord username, not a mention.
                message = await channel.send(
                    member.name,
                    allowed_mentions=discord.AllowedMentions.none(),
                )
                log.info(
                    "MESSAGE SENT | username=%s user_id=%s message_id=%s",
                    member.name, member.id, message.id,
                )

                if MESSAGE_WINDOW_SECONDS > 0:
                    await asyncio.sleep(MESSAGE_WINDOW_SECONDS)

                await message.delete()
                log.info(
                    "MESSAGE DELETED | username=%s user_id=%s message_id=%s",
                    member.name, member.id, message.id,
                )

                completed += 1
                failed_member = None

        except Exception:
            if failed_member is not None:
                log.exception(
                    "SCAN STOPPED | failed_username=%s failed_user_id=%s",
                    failed_member.name, failed_member.id,
                )
            else:
                log.exception("SCAN STOPPED | unexpected error")

            await interaction.followup.send(
                "The scan stopped because an operation failed. "
                "The bot will attempt to restore the channel permissions. "
                "Check the Railway deployment logs for details."
            )

        finally:
            try:
                await restore_overwrites(channel, original_overwrites)
                log.info("PERMISSIONS RESTORED | channel=%s", channel.id)
            except Exception:
                log.exception(
                    "CRITICAL | Could not restore channel permissions. "
                    "Restore them manually in Discord."
                )

            log.info("SCAN END | completed=%s total=%s", completed, len(members))

        await interaction.followup.send(
            f"Scan finished. Completed {completed}/{len(members)} tests. "
            "The bot attempted to restore the channel's original permissions. "
            "See Railway logs for the per-account timestamps."
        )


@runleaktest.error
async def runleaktest_error(
    interaction: discord.Interaction,
    error: app_commands.AppCommandError,
):
    if isinstance(error, app_commands.errors.MissingPermissions):
        message = "You need Administrator permission to run this command."
    else:
        log.exception("Slash command error", exc_info=error)
        message = "An error occurred. Check the Railway logs."

    if interaction.response.is_done():
        await interaction.followup.send(message, ephemeral=True)
    else:
        await interaction.response.send_message(message, ephemeral=True)


bot.run(TOKEN)
