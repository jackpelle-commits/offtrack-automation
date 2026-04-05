#!/usr/bin/env python3
"""Backfill content into existing Notion pages from beehiiv."""

import os
import sys
import requests
from html.parser import HTMLParser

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


def get_all_notion_pages():
    """Return all pages in the Notion database with their Beehiiv Post ID."""
    pages = []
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
            title_prop = page["properties"].get("Titolo", {}).get("title", [])
            title = title_prop[0]["plain_text"] if title_prop else "Untitled"
            if rt:
                pages.append({
                    "notion_page_id": page["id"],
                    "beehiiv_post_id": rt[0]["plain_text"],
                    "title": title,
                })
        if not body.get("has_more"):
            break
        payload["start_cursor"] = body["next_cursor"]
    return pages


def page_has_content(page_id):
    """Check if a Notion page already has blocks."""
    r = requests.get(
        f"{NOTION_BASE}/blocks/{page_id}/children",
        headers=notion_headers(),
        params={"page_size": 1},
        timeout=30,
    )
    r.raise_for_status()
    return len(r.json().get("results", [])) > 0


def get_beehiiv_post(post_id):
    r = requests.get(
        f"{BEEHIIV_BASE}/publications/{BEEHIIV_PUB_ID}/posts/{post_id}",
        headers=beehiiv_headers(),
        params=[("expand[]", "free_web_content"), ("expand[]", "free_email_content")],
        timeout=30,
    )
    r.raise_for_status()
    body = r.json()
    return body.get("data") or body


def extract_html_content(post):
    content = post.get("content") or {}
    if isinstance(content, dict):
        free = content.get("free") or {}
        for key in ("web", "email"):
            html = free.get(key)
            if html:
                return html
        for key in ("web", "email", "rss"):
            section = content.get(key) or {}
            html = section.get("html") or section.get("content")
            if html:
                return html
        if content.get("html"):
            return content["html"]
    return post.get("html") or post.get("web_html") or ""


def html_to_notion_blocks(html_content):
    class Parser(HTMLParser):
        def __init__(self):
            super().__init__()
            self.blocks = []
            self._buf = []
            self._tag = None
            self._skip = False
            self._SKIP_TAGS = {"script", "style", "head"}
            self._BLOCK_TAGS = {"p", "div", "li", "blockquote", "td", "th"}
            self._HEADING_TAGS = {"h1", "h2", "h3", "h4"}

        def _flush(self, block_type="paragraph"):
            text = "".join(self._buf).strip()
            self._buf = []
            if not text:
                return
            for chunk in [text[i : i + 2000] for i in range(0, len(text), 2000)]:
                if block_type.startswith("heading"):
                    self.blocks.append({
                        "object": "block",
                        "type": block_type,
                        block_type: {
                            "rich_text": [{"type": "text", "text": {"content": chunk}}]
                        },
                    })
                else:
                    self.blocks.append({
                        "object": "block",
                        "type": "paragraph",
                        "paragraph": {
                            "rich_text": [{"type": "text", "text": {"content": chunk}}]
                        },
                    })

        def handle_starttag(self, tag, attrs):
            self._tag = tag
            if tag in self._SKIP_TAGS:
                self._skip = True

        def handle_endtag(self, tag):
            if tag in self._SKIP_TAGS:
                self._skip = False
            if tag in self._BLOCK_TAGS:
                self._flush("paragraph")
            elif tag in self._HEADING_TAGS:
                level = min(int(tag[1]), 3)
                self._flush(f"heading_{level}")
            self._tag = None

        def handle_data(self, data):
            if not self._skip:
                self._buf.append(data)

    parser = Parser()
    parser.feed(html_content)
    parser._flush()
    return parser.blocks


def append_blocks_to_page(page_id, blocks):
    for i in range(0, len(blocks), 100):
        chunk = blocks[i : i + 100]
        r = requests.patch(
            f"{NOTION_BASE}/blocks/{page_id}/children",
            headers=notion_headers(),
            json={"children": chunk},
            timeout=30,
        )
        r.raise_for_status()


def main():
    print("=== Backfill beehiiv content → Notion pages ===\n")

    print("Fetching all Notion pages...")
    pages = get_all_notion_pages()
    print(f"  Found {len(pages)} pages\n")

    filled, skipped, errors = 0, 0, 0

    for p in pages:
        title = p["title"]
        notion_id = p["notion_page_id"]
        beehiiv_id = p["beehiiv_post_id"]

        # Skip pages that already have content
        if page_has_content(notion_id):
            print(f"  ~ Skipping (already has content): {title}")
            skipped += 1
            continue

        try:
            post = get_beehiiv_post(beehiiv_id)
            html = extract_html_content(post)
            if not html:
                print(f"  ! No HTML content found: {title}")
                errors += 1
                continue

            blocks = html_to_notion_blocks(html)
            if not blocks:
                print(f"  ! No blocks generated: {title}")
                errors += 1
                continue

            append_blocks_to_page(notion_id, blocks)
            print(f"  + Filled ({len(blocks)} blocks): {title}")
            filled += 1

        except Exception as e:
            print(f"  ! Error ({title}): {e}", file=sys.stderr)
            errors += 1

    print(f"\nDone — filled: {filled}, skipped: {skipped}, errors: {errors}")
    if errors:
        sys.exit(1)


if __name__ == "__main__":
    main()
