# Discord Visibility Test Bot (Railway)

A small `discord.py` bot that runs a sequential, username-based channel visibility test.

## Repository files

- `main.py` — bot and `/runleaktest` command
- `requirements.txt` — Python dependencies
- `Procfile` — Railway worker start command

## 1. Create the Discord bot

1. Create an application in the Discord Developer Portal.
2. Add a bot user and copy its token.
3. Under **Bot → Privileged Gateway Intents**, enable **Server Members Intent**.
4. Invite it to the source server with:
   - Manage Channels
   - View Channels
   - Send Messages
   - Read Message History
   - Manage Messages
5. Make sure the bot's role is high enough to manage the configured channel and relevant role overwrites.

Do not commit the bot token to GitHub.

## 2. Configure Railway

1. Push these files to a GitHub repository.
2. In Railway, create a project and deploy from that GitHub repository.
3. Add these variables under the service's **Variables** tab:

| Variable | Value |
|---|---|
| `DISCORD_TOKEN` | Your bot token |
| `GUILD_ID` | ID of the source Discord server |
| `CHANNEL_ID` | ID of the source test channel |
| `ROLE_IDS` | One or more role IDs to scan, separated by commas |

Example for scanning only two selected roles:

```text
ROLE_IDS=111111111111111111,222222222222222222
```

A member is included if they have **at least one** of the configured roles. Members who only have other roles are skipped. Members with multiple selected roles are tested once.

Optional variables:

| Variable | Default | Purpose |
|---|---:|---|
| `MESSAGE_WINDOW_SECONDS` | `3` | How long each username message remains before deletion |
| `PERMISSION_WAIT_SECONDS` | `1` | Wait after changing permissions before posting |

Railway should detect the `Procfile` and run `python main.py`. If it asks for a start command, use:

```bash
python main.py
```

## 3. Run the command

After the service starts, the bot syncs `/runleaktest` to the configured server. Run that command in the source server. Only a server administrator can start it.

The bot fetches the current members with the configured role, then processes them one at a time. It logs each username, user ID, message ID, and timestamp to the Railway deployment logs.

## Important limitations and precautions

- **Use a dedicated test channel.** This changes channel-wide permission overwrites and temporarily makes the channel unavailable to other ordinary members.
- The bot snapshots the channel's existing overwrites and attempts to restore them at the end, including after errors. If Railway stops/crashes the process or Discord rejects the restoration, you may need to restore permissions manually.
- Discord administrators and the server owner can bypass ordinary channel overwrites.
- This test can show which account had access during a captured message, but it cannot prove who physically operates that account.
- A mirror may process messages asynchronously, may not forward deleted messages, or may cache content. A message being deleted on the source server does not guarantee it was never received elsewhere.
- A short message window may be missed by the mirror. Test with accounts you control before running it against the full role.
- Railway container filesystems are not a reliable permanent log store. Use the Railway deployment logs for the run history.
