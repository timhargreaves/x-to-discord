import os
import sys
import requests
from dotenv import load_dotenv

# Load environment variables from .env file
load_dotenv()

BEARER = os.getenv("X_BEARER_TOKEN")
HTTP_TIMEOUT = 15

def get_user_id(username):
    url = f"https://api.twitter.com/2/users/by/username/{username}"
    headers = {"Authorization": f"Bearer {BEARER}"}
    resp = requests.get(url, headers=headers, timeout=HTTP_TIMEOUT)
    if resp.status_code >= 400:
        # The API explains the refusal in the body, so surface it.
        raise SystemExit(f"Lookup failed: {resp.status_code} {resp.text[:300]}")
    return resp.json()["data"]["id"]

if __name__ == "__main__":
    if not BEARER:
        raise SystemExit("Missing required environment variable: X_BEARER_TOKEN")

    username = sys.argv[1] if len(sys.argv) > 1 else input("Enter X username (without @): ")
    username = username.strip().lstrip("@")
    if not username:
        raise SystemExit("No username given")

    print(f"Numeric ID for @{username}: {get_user_id(username)}")
