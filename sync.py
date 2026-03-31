#!/usr/bin/env python3
"""Sync published Offtrack posts from beehiiv to Notion database."""

import os
import sys
import requests

BEEHIIV_API_KEY = os.environ["BEEHIIV_API_KEY"]
BEEHIIV_PUB_ID = "pub_054d74da-3c3d-4cda-8a2c-bae57068ded5"
BEEHIIV_BASE = "https://api.beehiiv.com/v2"

NOTION_TOKEN = os.environ["NOTION_TOKEN"]
NOTION_DB_ID = "1f650e95f67a45ec9e96fc25e2fda48e"
NOTION_BASE = "https://api.notion.com/v1"
NOTION_VERSION = "2022-06-28"


def beehiiv_headers():
    return {"Authorization": f"Bearer {BEEHIIV_API_KEY}"}


def notion_headers():
    return {
        "Authorization": f"Bearer {NOTION_TOKEN}",
        "Notion-Version": NOTION_VERSION,
        "Content-Type": "application/json",
    }


def get_beehiiv_published_posts():
    posts = []
    page = 1
    while True:
        r = requests.get(
            f"{BEEHIIV_BASE}/publications/{BEEHIIV_PUB_ID}/posts",
            headers=beehiiv_headers(),
            params={"status": "confirmed", "limit": 100, "page": page},
            timeout=30,
        )
        r.raise_for_status()
        body = r.json()
        batch = body.get("data") or body.get("posts") or []
        posts.extend(batch)
        pagination = body.get("pagination") or {}
        total_pages = body.get("totalPages") or pagination.get("total_pages") or 1
        if page >= int(total_pages):
            break
        page += 1
    return posts


def get_beehiiv_post(post_id):
    r = requests.get(
        f"{BEEHIIV_BASE}/publications/{BEEHIIV_PUB_ID}/posts/{post_id}",
        headers=beehiiv_headers(),
        timeout=30,
    )
    r.raise_for_status()
    body = r.json()
    return body.get("data") or body


def get_existing_beehiiv_ids():
    ids = set()
    payload = {"page_size": 100}
    while True:
        r = requests.post(
            f"{NOTION_BASE}/databases/{NOTION_DB_ID}/query",
            headers=notion_headers(),
            json=payload,
            timeout=30,
        )
        r.raise_for_status()
        body = r.json()
        for page in body.get("results", []):
            rt = page["properties"].get("Beehiiv Post ID", {}).get("rich_text", [])
            if rt:
                ids.add(rt[0]["plain_text"])
        if not body.get("has_more"):
            break
        payload["start_cursor"] = body["next_cursor"]
    return ids


def create_notion_page(post):
    title = post.get("title", "Untitled")
    subtitle = post.get("subtitle") or ""
    url = post.get("url") or post.get("web_url") or ""
    post_id = post.get("id", "")
    scheduled = post.get("scheduled_at") or post.get("created_at", "")
    date_str = scheduled[:10] if scheduled else None

    properties = {
        "Titolo": {"title": [{"text": {"content": title}}]},
        "Status": {"select": {"name": "Sent"}},
        "Beehiiv Post ID": {"rich_text": [{"text": {"content": post_id}}]},
    }
    if url:
        properties["Link Beehiiv"] = {"url": url}
    if subtitle:
        properties["Sintesi"] = {"rich_text": [{"text": {"content": subtitle[:2000]}}]}
    if date_str:
        properties["Data Pubblicazione"] = {"date": {"start": date_str}}

    r = requests.post(
        f"{NOTION_BASE}/pages",
        headers=notion_headers(),
        json={"parent": {"database_id": NOTION_DB_ID}, "properties": properties},
        timeout=30,
    )
    r.raise_for_status()
    return r.json()


def main():
    print("=== Offtrack beehiiv → Notion Sync ===")

    print("Fetching published posts from beehiiv...")
    posts = get_beehiiv_published_posts()
    print(f"  Found {len(posts)} published posts")

    print("Fetching existing entries from Notion...")
    existing_ids = get_existing_beehiiv_ids()
    print(f"  Found {len(existing_ids)} existing entries")

    new_posts = [p for p in posts if p["id"] not in existing_ids]
    print(f"  New posts to add: {len(new_posts)}")

    added, errors = 0, 0
    for p in new_posts:
        try:
            detail = get_beehiiv_post(p["id"])
            create_notion_page(detail)
            print(f"  + Added: {p['title']}")
            added += 1
        except Exception as e:
            print(f"  ! Error ({p['id']}): {e}", file=sys.stderr)
            errors += 1

    skipped = len(posts) - len(new_posts)
    print(f"\nDone — added: {added}, skipped: {skipped}, errors: {errors}")
    if errors:
        sys.exit(1)


if __name__ == "__main__":
    main()
