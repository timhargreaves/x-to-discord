X to Discord Bot

A lightweight Python bot that fetches tweets from a specified X (Twitter) account and posts them into a Discord channel via webhook. It runs automatically on a schedule using GitHub Actions.

🚀 Features

Fetches recent tweets from a target X account using the Twitter API v2.

Filters tweets by keyword (e.g. leaf, cardboard, garbage). Keywords are matched as literal, case-insensitive substrings; lines starting with # are comments.

Avoids duplicate posts by tracking the last seen tweet ID in last_seen.txt.

Posts filtered tweets into Discord with a single embed (long URL only), falling back to the tweet text when the tweet contains no link.

Excludes retweets and replies, so only the account's own announcements are considered.

Runs on a schedule (once daily at 23:00 UTC) or manually via workflow dispatch.



⚙️ Setup

1. Environment Variables

The bot requires secrets stored in GitHub Actions environment (e.g. x-to-discord-env):

X_BEARER_TOKEN → Twitter API bearer token

X_USER_ID → Numeric ID of the target X account

DISCORD_WEBHOOK → Discord webhook URL

You can also use a local .env file for testing:

X_BEARER_TOKEN=your_token_here

X_USER_ID=123456789

DISCORD_WEBHOOK=https://discord.com/api/webhooks/...

2. Dependencies

Install required packages locally:

pip install -r requirements.txt



💻 Running Locally

python app.py

This will fetch tweets, filter them, and post to your Discord webhook.



🔄 GitHub Actions Workflow

The workflow (.github/workflows/run-bot.yml) runs the bot automatically.



📖 Notes

API access: reading a user's timeline requires the X API Basic tier or above. The free tier cannot read tweets and returns 403 regardless of configuration.

Rate limits: if the X API returns 429, the run stops without advancing last_seen and the next run resumes from the same point.

Embeds: Only the long URL is posted to Discord to avoid duplicate embeds.

Persistence: last_seen.txt ensures tweets aren’t reposted. It is stored in the GitHub Actions cache, which expires after seven days of disuse. When it is missing, the bot records the newest tweet and posts nothing, rather than treating the whole timeline as new.

Delivery: if a Discord post fails, the run stops without advancing past that tweet so the next run retries it.

Scheduling: GitHub cron is UTC only and best effort, so runs can be delayed or skipped under load.
