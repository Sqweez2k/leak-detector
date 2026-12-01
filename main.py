
import os
import asyncio
import logging
from datetime import datetime, timezone

import discord
from discord.ext import commands
from discord import app_commands

# Required Railway environment variables:
# DISCORD_TOKEN, GUILD_ID, CHANNEL_ID, ROLE_IDS
# Optional: MESSAGE_WINDOW_SECONDS (default 3)
#           PERMISSION_WAIT_SECONDS (default 1)

TOKEN = os.environ["DISCORD_TOKEN"]
GUILD_ID = int(os.environ["GUILD_ID"])
CHANNEL_ID = int(os.environ["CHANNEL_ID"])

ROLE_IDS = {
    int(role_id.strip())
    for role_id in os.environ["ROLE_IDS"].split(",")
    if role_id.strip()
}

# Your Discord user ID for progress DMs
PROGRESS_USER_ID = 1397793565966336152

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
    changed = {
        target: discord.PermissionOverwrite.from_pair(*overwrite.pair())
        for target, overwrite in original_overwrites.items()
    }

    everyone = channel.guild.default_role
    if everyone not in changed:
        changed[everyone] = discord.PermissionOverwrite()

    for overwrite in changed.values():
        overwrite.view_channel = False

    changed[member] = discord.PermissionOverwrite(
        view_channel=True,
        read_message_history=True,
        send_messages=False,
    )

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


async def update_progress_dm(progress_message, scan_number, total):
    content = f"Scan {scan_number}/{total}"

    try:
        if progress_message is None:
            user = await bot.fetch_user(PROGRESS_USER_ID)
            dm_channel = await user.create_dm()
            progress_message = await dm_channel.send(content)
        else:
            await progress_message.edit(content=content)

        return progress_message

    except discord.Forbidden:
        log.warning("Could not DM progress updates. Check DM privacy settings.")
    except Exception:
        log.exception("Failed to update progress DM")

    return progress_message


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
            role_id for role_id, role in zip(ROLE_IDS, roles)
            if role is None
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
            await interaction.followup.send(
                "Could not resolve the bot's server member."
            )
            return

        members = [
            member
            async for member in guild.fetch_members(limit=None)
            if any(role in member.roles for role in roles)
            and not member.bot
        ]

        if not members:
            await interaction.followup.send(
                "No non-bot members currently have that role."
            )
            return

        original_overwrites = dict(channel.overwrites)

        completed = 0
        failed_member = None
        progress_message = None

        log.info(
            "SCAN START | guild=%s channel=%s roles=%s members=%s",
            guild.id,
            channel.id,
            ",".join(str(role.id) for role in roles),
            len(members),
        )

        try:
            for scan_number, member in enumerate(members, start=1):
                failed_member = member

                # Update your DM with the current scan number.
                progress_message = await update_progress_dm(
                    progress_message,
                    scan_number,
                    len(members),
                )

                log.info(
                    "TEST START | scan=%s/%s username=%s display_name=%s user_id=%s",
                    scan_number,
                    len(members),
                    member.name,
                    member.display_name,
                    member.id,
                )

                await isolate_for_member(
                    channel,
                    member,
                    bot_member,
                    original_overwrites,
                )

                if PERMISSION_WAIT_SECONDS > 0:
                    await asyncio.sleep(PERMISSION_WAIT_SECONDS)

                message = await channel.send(
                    member.name,
                    allowed_mentions=discord.AllowedMentions.none(),
                )

                log.info(
                    "MESSAGE SENT | username=%s user_id=%s message_id=%s",
                    member.name,
                    member.id,
                    message.id,
                )

                if MESSAGE_WINDOW_SECONDS > 0:
                    await asyncio.sleep(MESSAGE_WINDOW_SECONDS)

                await message.delete()

                log.info(
                    "MESSAGE DELETED | username=%s user_id=%s message_id=%s",
                    member.name,
                    member.id,
                    message.id,
                )

                completed += 1
                failed_member = None

        except Exception:
            if failed_member is not None:
                log.exception(
                    "SCAN STOPPED | failed_username=%s failed_user_id=%s",
                    failed_member.name,
                    failed_member.id,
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

            log.info(
                "SCAN END | completed=%s total=%s",
                completed,
                len(members),
            )

        # Final DM status
        if progress_message is not None:
            try:
                await progress_message.edit(
                    content=f"Scan finished: {completed}/{len(members)} completed."
                )
            except Exception:
                log.exception("Could not update final progress DM")

        await interaction.followup.send(
            f"Scan finished. Completed {completed}/{len(members)} tests. "
            "The bot attempted to restore the channel's original permissions. "
            "See Railway logs for details."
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
