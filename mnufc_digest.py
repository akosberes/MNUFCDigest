import os
import re
from collections import defaultdict
from datetime import datetime, timedelta, timezone
import requests

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
X_BEARER_TOKEN = os.environ["X_BEARER_TOKEN"]
DISCORD_WEBHOOK_URL = os.environ["DISCORD_WEBHOOK_URL"]

SEARCH_QUERY = '("Minnesota United" MLS) -is:retweet lang:en'
LOOKBACK_DAYS = 3
MAX_RESULTS_PER_PAGE = 50  # Lower this to control pay-per-use read costs ($0.005/post)

# Add or update players/keywords here. Order matters only for readability.
# Keys are display names; values are lists of regex patterns to match.
ENTITY_PATTERNS = {
    "Dayne St. Clair": [r"\bdayne\b", r"\bst\.?\s*clair\b", r"\bdsc\b"],
    "Bongokuhle Hlongwane": [r"\bbongi\b", r"\bhlongwane\b"],
    "Kelvin Yeboah": [r"\byeboah\b"],
    "Tani Oluwaseyi": [r"\boluwaseyi\b", r"\btani\b"],
    "Joaquín Pereyra": [r"\bpereyra\b"],
    "Robin Lod": [r"\brobin lod\b", r"\blod\b"],
    "Michael Boxall": [r"\bboxall\b"],
    "Jefferson Díaz": [r"\bd[ií]az\b"],
    "Wil Trapp": [r"\btrapp\b"],
    "Carlos Harvey": [r"\bcarlos harvey\b", r"\bharvey\b"],
    "Eric Ramsay (Head Coach)": [r"\bramsay\b"],
    "Minnesota United FC (Club / General)": [
        r"\bminnesota united\b",
        r"\bmnufc\b",
        r"\bloons\b",
        r"\ballianz field\b",
    ],
}


# ---------------------------------------------------------------------------
# X API v2 Search
# ---------------------------------------------------------------------------
def fetch_recent_tweets(query: str, days: int = 3) -> tuple[list[dict], dict[str, dict]]:
    """Fetch tweets from the last `days` using X API v2 Recent Search."""
    start_time = (datetime.now(timezone.utc) - timedelta(days=days)).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )

    url = "https://api.x.com/2/tweets/search/recent"
    headers = {"Authorization": f"Bearer {X_BEARER_TOKEN}"}
    params = {
        "query": query,
        "start_time": start_time,
        "max_results": MAX_RESULTS_PER_PAGE,
        "tweet.fields": "created_at,author_id,text",
        "expansions": "author_id",
        "user.fields": "username,name",
    }

    response = requests.get(url, headers=headers, params=params, timeout=30)
    response.raise_for_status()
    payload = response.json()

    tweets = payload.get("data", [])
    users = {
        u["id"]: u for u in payload.get("includes", {}).get("users", [])
    }
    return tweets, users


# ---------------------------------------------------------------------------
# Aggregation
# ---------------------------------------------------------------------------
def aggregate_by_entity(
    tweets: list[dict], users: dict[str, dict]
) -> dict[str, list[dict]]:
    """Group tweets by player or club category, preserving source metadata."""
    grouped: dict[str, list[dict]] = defaultdict(list)

    for tweet in tweets:
        text = tweet["text"]
        author = users.get(tweet.get("author_id", ""), {})
        username = author.get("username", "unknown")
        tweet_url = f"https://x.com/{username}/status/{tweet['id']}"
        snippet = re.sub(r"\s+", " ", text).strip()
        if len(snippet) > 140:
            snippet = snippet[:137] + "..."

        entry = {
            "author": f"@{username}",
            "url": tweet_url,
            "created_at": tweet.get("created_at", "")[:10],
            "snippet": snippet,
        }

        matched_any = False
        for entity, patterns in ENTITY_PATTERNS.items():
            # Skip the general club catch-all during the first pass so player tweets
            # stay neatly grouped under the specific player
            if entity.startswith("Minnesota United FC"):
                continue
            if any(re.search(p, text, re.IGNORECASE) for p in patterns):
                grouped[entity].append(entry)
                matched_any = True

        if not matched_any:
            grouped["Minnesota United FC (Club / General)"].append(entry)

    # Sort categories by mention count (descending)
    return dict(sorted(grouped.items(), key=lambda kv: len(kv[1]), reverse=True))


# ---------------------------------------------------------------------------
# Discord Webhook Delivery
# ---------------------------------------------------------------------------
def post_to_discord(grouped: dict[str, list[dict]], total_tweets: int) -> None:
    """Send aggregated results to Discord, respecting the 2,000-char limit."""
    header = (
        f"**Minnesota United MLS — 3-Day X/Twitter Digest** "
        f"({total_tweets} posts found)\n"
        f"{'─' * 40}"
    )

    if not grouped:
        requests.post(
            DISCORD_WEBHOOK_URL,
            json={"content": f"{header}\nNo matching posts found in the last {LOOKBACK_DAYS} days."},
            timeout=15,
        ).raise_for_status()
        return

    chunks: list[str] = []
    current_chunk = header

    for entity, entries in grouped.items():
        section_lines = [f"\n**{entity}** ({len(entries)})"]
        for e in entries:
            # Wrap URL in <> to suppress Discord link-preview spam
            line = f"• {e['author']} ({e['created_at']}): {e['snippet']} [Source](<{e['url']}>)"
            section_lines.append(line)

        section_text = "\n".join(section_lines)

        if len(current_chunk) + len(section_text) + 1 <= 1900:
            current_chunk += "\n" + section_text
        else:
            chunks.append(current_chunk)
            # If a single entity section is huge, split line by line
            if len(section_text) > 1900:
                sub = f"**{entity}** ({len(entries)})"
                for line in section_lines[1:]:
                    if len(sub) + len(line) + 1 <= 1900:
                        sub += "\n" + line
                    else:
                        chunks.append(sub)
                        sub = line
                current_chunk = sub
            else:
                current_chunk = section_text

    if current_chunk:
        chunks.append(current_chunk)

    for chunk in chunks:
        resp = requests.post(
            DISCORD_WEBHOOK_URL,
            json={"content": chunk},
            timeout=15,
        )
        resp.raise_for_status()


def main() -> None:
    tweets, users = fetch_recent_tweets(SEARCH_QUERY, days=LOOKBACK_DAYS)
    grouped = aggregate_by_entity(tweets, users)
    post_to_discord(grouped, total_tweets=len(tweets))
    print(f"Sent {len(tweets)} tweets across {len(grouped)} groups to Discord.")


if __name__ == "__main__":
    main()
