import os
import requests
import sys
import time
from pathlib import Path
from zoneinfo import ZoneInfo
from datetime import datetime
import re
from dotenv import load_dotenv

# Load environment variables from .env (for local development)
load_dotenv()

# Environment variables
BEARER = os.getenv("X_BEARER_TOKEN")
DISCORD_WEBHOOK = os.getenv("DISCORD_WEBHOOK")
USER_ID = os.getenv("X_USER_ID")  # numeric ID of target account

API_BASE = "https://api.twitter.com/2"
HTTP_TIMEOUT = 15  # seconds, applied to connect and read
MAX_RESULTS = 100  # API accepts 5..100
SEED_RESULTS = 5  # smallest page the API allows, used to seed the watermark
DISCORD_LIMIT = 2000  # max characters in a webhook message

# Anchor to the script's directory so the bot runs from any working directory.
BASE_DIR = Path(__file__).resolve().parent

MISSING = [name for name, value in (
    ("X_BEARER_TOKEN", BEARER),
    ("DISCORD_WEBHOOK", DISCORD_WEBHOOK),
    ("X_USER_ID", USER_ID),
) if not value]
if MISSING:
    raise RuntimeError(f"Missing required environment variables: {', '.join(MISSING)}")

# --- Keywords/regex filter ---
KEYWORDS_FILE = BASE_DIR / "keywords.txt"

def load_keywords():
    """Read keywords from keywords.txt, one per line. '#' starts a comment."""
    if not KEYWORDS_FILE.exists():
        raise RuntimeError(f"Keywords file {KEYWORDS_FILE} not found")
    lines = KEYWORDS_FILE.read_text(encoding="utf-8").splitlines()
    return [s for s in (line.strip() for line in lines)
            if s and not s.startswith("#")]

def compile_keywords(keywords):
    """Build a case-insensitive literal-substring matcher."""
    if not keywords:
        # An empty pattern matches every string, which would forward everything.
        raise RuntimeError(f"No keywords configured in {KEYWORDS_FILE}")
    return re.compile("|".join(re.escape(k) for k in keywords), re.IGNORECASE)

KEYWORDS = load_keywords()
REGEX = compile_keywords(KEYWORDS)

# Track last seen tweet
LAST_SEEN_FILE = BASE_DIR / "last_seen.txt"

def get_last_seen():
    """Return the watermark tweet ID, or None if it is unset or unreadable."""
    try:
        raw = LAST_SEEN_FILE.read_text().strip()
    except FileNotFoundError:
        return None
    if not raw.isdigit():
        print(f"Unreadable state {raw[:50]!r}, treating as first run", flush=True)
        return None
    return int(raw)

def set_last_seen(tweet_id):
    tmp = LAST_SEEN_FILE.with_suffix(".tmp")
    tmp.write_text(str(tweet_id))
    os.replace(tmp, LAST_SEEN_FILE)


class RateLimited(Exception):
    """X asked us to back off; abandon this run without advancing state."""


def _get_with_retry(url, headers, params, attempts=3):
    """GET with bounded backoff on network errors and 5xx."""
    last_error = None

    for i in range(attempts):
        try:
            resp = requests.get(url, headers=headers, params=params,
                                timeout=HTTP_TIMEOUT)
        except requests.RequestException as e:
            last_error = e
            time.sleep(2 ** i)
            continue

        if resp.status_code == 429:
            reset = resp.headers.get("x-rate-limit-reset", "unknown")
            raise RateLimited(f"429 from X (x-rate-limit-reset={reset})")

        if resp.status_code >= 500:
            last_error = requests.HTTPError(f"{resp.status_code} {resp.text[:200]}")
            time.sleep(2 ** i)
            continue

        if resp.status_code >= 400:
            # The API explains the refusal in the body, so surface it.
            raise requests.HTTPError(f"{resp.status_code} {resp.text[:300]}",
                                     response=resp)

        return resp

    raise last_error


def get_tweets(since_id=None, max_results=MAX_RESULTS):
    """Fetch the target user's tweets newer than since_id."""
    url = f"{API_BASE}/users/{USER_ID}/tweets"
    headers = {"Authorization": f"Bearer {BEARER}"}
    params = {
        "max_results": max_results,
        "tweet.fields": "created_at,entities",
        "exclude": "retweets,replies",
    }
    if since_id:  # since_id must be a real tweet ID, so omit it when unset
        params["since_id"] = str(since_id)

    resp = _get_with_retry(url, headers, params)
    payload = resp.json()
    tweets = payload.get("data", [])

    if payload.get("meta", {}).get("result_count", 0) >= max_results:
        print(f"Warning: filled the {max_results}-tweet page; older tweets in "
              "this window were not fetched", flush=True)

    # Logging: Eastern Time timestamp + tweet ID + first 50 chars
    for t in tweets:
        tid = t.get("id", "UNKNOWN_ID")
        ts_raw = t.get("created_at", None)

        if ts_raw:
            # Convert Twitter's UTC timestamp to Eastern Time
            ts_utc = datetime.fromisoformat(ts_raw.replace("Z", "+00:00"))
            ts_et = ts_utc.astimezone(ZoneInfo("America/New_York"))
            ts_str = ts_et.strftime("%Y-%m-%d %H:%M:%S %Z")
        else:
            ts_str = "UNKNOWN_TIME"

        preview = t.get("text", "")[:50].replace("\n", " ")
        print(f"[{ts_str}] [Tweet ID {tid}] {preview}", flush=True)

    return tweets


def format_tweet(tweet):
    """Prefer the tweet's long URL so Discord renders a single embed."""
    for url in tweet.get("entities", {}).get("urls", []):
        expanded = url.get("expanded_url", "")
        # Media and quoted tweets expand to the tweet itself, which adds nothing.
        if expanded and "/status/" not in expanded:
            return expanded

    text = tweet.get("text", "")
    if len(text) > DISCORD_LIMIT:
        return text[:DISCORD_LIMIT - 1] + "…"
    return text


class PermanentPostError(Exception):
    """Discord rejected the message; retrying it will not help."""


def post_to_discord(message):
    """Send a message to Discord. Returns True once delivered."""
    for i in range(3):
        try:
            r = requests.post(DISCORD_WEBHOOK, json={"content": message},
                              timeout=HTTP_TIMEOUT)
        except requests.RequestException as e:
            print(f"Discord network error: {e}", flush=True)
            time.sleep(2 ** i)
            continue

        if r.status_code in (200, 204):
            return True

        if r.status_code == 429:
            try:
                wait = float(r.json().get("retry_after", 5))
            except (ValueError, TypeError, AttributeError):
                wait = 5.0
            print(f"Discord rate limited, waiting {wait:.1f}s", flush=True)
            time.sleep(min(wait, 30))
            continue

        if r.status_code >= 500:
            time.sleep(2 ** i)
            continue

        raise PermanentPostError(f"{r.status_code} {r.text[:300]}")

    return False


def seed_last_seen():
    """Set the watermark to the newest tweet without posting anything."""
    tweets = get_tweets(max_results=SEED_RESULTS)
    newest = max((int(t["id"]) for t in tweets
                  if str(t.get("id", "")).isdigit()), default=0)
    if not newest:
        # Storing 0 would read back as "no watermark" and post the next page
        # in full. Leave the state unset so the next run seeds again.
        print("No tweets returned, leaving last_seen unset.", flush=True)
        return
    print(f"No stored state. Seeding last_seen to {newest} without posting.",
          flush=True)
    set_last_seen(newest)


def main():
    last_seen_int = get_last_seen()

    try:
        if last_seen_int is None:
            # First run, or the Actions cache expired. Starting from zero would
            # treat the whole timeline as new and flood the channel.
            seed_last_seen()
            return 0

        tweets = get_tweets(since_id=last_seen_int)
    except RateLimited as e:
        # Leave last_seen untouched; since_id makes the next run resume here.
        print(f"{e}. Skipping this run.", flush=True)
        return 0

    max_seen = last_seen_int

    # Sort tweets by ID so they are oldest → newest because X API doesn't guarantee order
    tweets = sorted((t for t in tweets if str(t.get("id", "")).isdigit()),
                    key=lambda t: int(t["id"]))

    for tweet in tweets:
        tid = int(tweet["id"])
        text = tweet.get("text", "")

        # Skip anything we've already processed
        if tid <= last_seen_int:
            continue

        # Keyword match → post to Discord
        if REGEX.search(text):
            try:
                delivered = post_to_discord(format_tweet(tweet))
            except PermanentPostError as e:
                print(f"Tweet {tid} is undeliverable, skipping: {e}", flush=True)
                delivered = True

            if not delivered:
                # Stop below this tweet so the next run retries it.
                print(f"Delivery failed for Tweet ID {tid}, stopping", flush=True)
                break

            print(f"Matched keyword in Tweet ID {tid}", flush=True)

        # Advance pointer only once the tweet is accounted for
        max_seen = tid

    # Update last_seen once per run
    print(f"Updating last_seen to {max_seen}", flush=True)
    set_last_seen(max_seen)
    return 0


if __name__ == "__main__":
    sys.exit(main())
