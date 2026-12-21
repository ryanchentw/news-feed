#!/usr/bin/env python3
"""Deterministic helpers for the daily AI news run (driven by run.sh + `claude -p`).

Standard library only. Subcommands:
    candidates  fetch RSS sources -> JSON on stdout (fresh items + what is already published)
    publish     merge curated items (Claude's output, or raw candidates) into docs/feed.xml
    slack       post the items added today to $SLACK_WEBHOOK_URL
"""
from __future__ import annotations

import argparse
import json
import os
import concurrent.futures as cf
import email.utils
import hashlib
import html
import re
import sys
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path

# (name, url, needs_keyword_filter) -- general tech feeds get filtered for AI topics.
SOURCES = [
    ("OpenAI", "https://openai.com/news/rss.xml", False),
    ("Google AI", "https://blog.google/technology/ai/rss/", False),
    ("Google DeepMind", "https://deepmind.google/blog/rss.xml", False),
    ("Hugging Face", "https://huggingface.co/blog/feed.xml", False),
    ("TechCrunch AI", "https://techcrunch.com/category/artificial-intelligence/feed/", False),
    ("The Verge AI", "https://www.theverge.com/rss/ai-artificial-intelligence/index.xml", False),
    ("VentureBeat AI", "https://venturebeat.com/category/ai/feed/", False),
    ("Ars Technica AI", "https://arstechnica.com/ai/feed/", False),
    ("MIT Tech Review AI", "https://www.technologyreview.com/topic/artificial-intelligence/feed", False),
    ("Hacker News", "https://hnrss.org/frontpage?points=100", True),
]

AI_PATTERN = re.compile(
    r"\b(AI|A\.I\.|artificial intelligence|machine learning|deep learning|LLMs?|GPT|"
    r"Claude|Gemini|Llama|Mistral|OpenAI|Anthropic|DeepMind|neural|transformer|"
    r"diffusion|chatbot|agents?|generative)\b",
    re.IGNORECASE,
)

RETENTION_DAYS = 14
MAX_ITEMS = 300
TIMEOUT = 20
UA = "ai-news-feed-bot/1.0 (+https://github.com)"

ATOM = "{http://www.w3.org/2005/Atom}"
DC = "{http://purl.org/dc/elements/1.1/}"


# ---------- helpers ----------
def text(el, *tags) -> str:
    for tag in tags:
        found = el.find(tag)
        if found is not None and (found.text or "").strip():
            return found.text.strip()
    return ""


def parse_date(value: str) -> datetime | None:
    if not value:
        return None
    try:
        dt = email.utils.parsedate_to_datetime(value)  # RFC 822 (RSS)
    except (TypeError, ValueError):
        try:
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))  # ISO 8601 (Atom)
        except ValueError:
            return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def clean_summary(raw: str, limit: int = 400) -> str:
    plain = html.unescape(re.sub(r"<[^>]+>", " ", raw or ""))
    plain = re.sub(r"\s+", " ", plain).strip()
    return plain if len(plain) <= limit else plain[: limit - 1].rsplit(" ", 1)[0] + "…"


def normalize_link(link: str) -> str:
    return re.sub(r"[?#].*$", "", link.strip()).rstrip("/").lower()


# ---------- fetch & parse ----------
def fetch(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
        return resp.read()


def parse_feed(data: bytes, source: str, feed_url: str = "") -> list[dict]:
    root = ET.fromstring(data)
    items = []
    if root.tag == f"{ATOM}feed":
        for e in root.findall(f"{ATOM}entry"):
            link_el = e.find(f"{ATOM}link[@rel='alternate']")
            if link_el is None:
                link_el = e.find(f"{ATOM}link")
            items.append({
                "title": text(e, f"{ATOM}title"),
                "link": link_el.get("href", "") if link_el is not None else "",
                "summary": text(e, f"{ATOM}summary", f"{ATOM}content"),
                "date": parse_date(text(e, f"{ATOM}published", f"{ATOM}updated")),
                "source": source,
                "feed_url": feed_url,
            })
    else:  # RSS 2.0 / RDF
        for i in root.iter():
            if i.tag.split("}")[-1] != "item":
                continue
            ns = i.tag[: i.tag.index("}") + 1] if "}" in i.tag else ""
            items.append({
                "title": text(i, f"{ns}title", "title"),
                "link": text(i, f"{ns}link", "link", "guid"),
                "summary": text(i, f"{ns}description", "description"),
                "date": parse_date(text(i, "pubDate", f"{DC}date")),
                "source": source,
                "feed_url": feed_url,
            })
    return [it for it in items if it["title"] and it["link"]]


def collect(name: str, url: str, filtered: bool) -> list[dict]:
    items = parse_feed(fetch(url), name, url)
    if filtered:
        items = [it for it in items if AI_PATTERN.search(f"{it['title']} {it['summary']}")]
    return items


# ---------- existing feed (for history) ----------
def load_existing(path: Path) -> list[dict]:
    if not path.exists():
        return []
    try:
        root = ET.parse(path).getroot()
    except ET.ParseError:
        return []
    out = []
    for i in root.iter("item"):
        out.append({
            "title": text(i, "title"),
            "link": text(i, "link"),
            "summary": text(i, "description"),
            "date": parse_date(text(i, "pubDate")),
            "source": text(i, "source"),
            "feed_url": (i.find("source").get("url", "") if i.find("source") is not None else ""),
        })
    return out


# ---------- output ----------
def write_rss(items: list[dict], path: Path, site_url: str, now: datetime) -> None:
    rss = ET.Element("rss", version="2.0", attrib={"xmlns:atom": "http://www.w3.org/2005/Atom"})
    ch = ET.SubElement(rss, "channel")
    feed_url = site_url.rstrip("/") + "/" + path.name
    for tag, val in [
        ("title", "Daily AI News"),
        ("link", site_url),
        ("description", "AI news collected and curated daily by Claude."),
        ("language", "en"),
        ("lastBuildDate", email.utils.format_datetime(now)),
        ("ttl", "1440"),
    ]:
        ET.SubElement(ch, tag).text = val
    ET.SubElement(ch, "atom:link", href=feed_url, rel="self", type="application/rss+xml")

    for it in items:
        el = ET.SubElement(ch, "item")
        ET.SubElement(el, "title").text = it["title"]
        ET.SubElement(el, "link").text = it["link"]
        ET.SubElement(el, "guid", isPermaLink="false").text = item_id(it)
        ET.SubElement(el, "description").text = it["summary"]
        ET.SubElement(el, "pubDate").text = email.utils.format_datetime(it["date"])
        ET.SubElement(el, "source", url=it.get("feed_url") or site_url).text = it["source"]

    ET.indent(rss)
    path.parent.mkdir(parents=True, exist_ok=True)
    ET.ElementTree(rss).write(path, encoding="utf-8", xml_declaration=True)


def item_id(it: dict) -> str:
    return hashlib.sha1(normalize_link(it["link"]).encode()).hexdigest()


def title_key(title: str) -> str:
    return re.sub(r"\W+", "", title.lower())


# ---------- subcommand: candidates ----------
def cmd_candidates(args) -> int:
    now = datetime.now(timezone.utc)
    existing = load_existing(Path(args.feed))
    seen_l = {normalize_link(i["link"]) for i in existing}
    seen_t = {title_key(i["title"]) for i in existing}

    fresh, failures = [], 0
    with cf.ThreadPoolExecutor(max_workers=8) as pool:
        futures = {pool.submit(collect, *s): s[0] for s in SOURCES}
        for fut in cf.as_completed(futures):
            name = futures[fut]
            try:
                got = fut.result()
                print(f"  ok   {name:<20} {len(got):>3} items", file=sys.stderr)
                fresh.extend(got)
            except Exception as exc:  # one bad source must not kill the run
                failures += 1
                print(f"  FAIL {name:<20} {exc}", file=sys.stderr)

    cutoff = now - timedelta(hours=args.hours)
    candidates = []
    for it in fresh:
        d = it["date"] or now
        kl, kt = normalize_link(it["link"]), title_key(it["title"])
        if d < cutoff or kl in seen_l or kt in seen_t:
            continue
        seen_l.add(kl)
        seen_t.add(kt)
        candidates.append({
            "title": it["title"], "link": it["link"], "source": it["source"],
            "feed_url": it["feed_url"], "published": d.isoformat(),
            "summary": clean_summary(it["summary"], 300),
        })
    candidates.sort(key=lambda x: x["published"], reverse=True)

    recent_cut = now - timedelta(days=3)
    published = [{"title": i["title"], "source": i["source"], "link": i["link"]}
                 for i in existing if i["date"] and i["date"] >= recent_cut]
    json.dump({"already_published_last_3_days": published, "candidates": candidates},
              sys.stdout, ensure_ascii=False, indent=1)
    print(f"{len(candidates)} new candidates, {len(published)} recently published, "
          f"{failures} source(s) failed", file=sys.stderr)
    return 1 if failures == len(SOURCES) else 0


# ---------- subcommand: publish ----------
def extract_json_array(raw: str) -> list:
    """Pull the JSON array out of Claude's reply (tolerates prose or code fences)."""
    raw = raw.strip()
    m = re.search(r"```(?:json)?\s*(\[.*\])\s*```", raw, re.S)
    if m:
        raw = m.group(1)
    else:
        start, end = raw.find("["), raw.rfind("]")
        if start == -1 or end == -1:
            raise ValueError("no JSON array in input")
        raw = raw[start:end + 1]
    data = json.loads(raw)
    if not isinstance(data, list):
        raise ValueError("top-level JSON is not an array")
    return data


def normalize_incoming(raw_items: list, now: datetime) -> list[dict]:
    out = []
    for r in raw_items:
        if not isinstance(r, dict):
            continue
        title = clean_summary(str(r.get("title", "")), 200)
        link = str(r.get("link", "")).strip()
        if not title or not re.match(r"https?://", link):
            continue
        summary = clean_summary(str(r.get("summary", "")), 600)
        also = [a for a in r.get("also_covered_by") or []
                if isinstance(a, dict) and re.match(r"https?://", str(a.get("link", "")))]
        if also:
            summary += " | Also covered by: " + ", ".join(
                f"{clean_summary(str(a.get('source') or 'link'), 40)} ({a['link']})" for a in also[:5])
        out.append({
            "title": title, "link": link, "summary": summary,
            "source": clean_summary(str(r.get("source") or "Web"), 60),
            "feed_url": str(r.get("feed_url", "")) if re.match(r"https?://", str(r.get("feed_url", ""))) else "",
            "date": min(parse_date(str(r.get("published", ""))) or now, now),
        })
    return out


def cmd_publish(args) -> int:
    now = datetime.now(timezone.utc)
    out = Path(args.feed)
    raw = Path(args.items).read_text(encoding="utf-8")
    if args.raw_candidates:  # fallback path: output of `candidates`, uncurated
        incoming = json.loads(raw)["candidates"][: args.fallback_limit]
    else:
        incoming = extract_json_array(raw)
    new = normalize_incoming(incoming, now)

    existing = load_existing(out)
    seen_l = {normalize_link(i["link"]) for i in existing}
    seen_t = {title_key(i["title"]) for i in existing}
    added = []
    for it in new:
        kl, kt = normalize_link(it["link"]), title_key(it["title"])
        if kl in seen_l or kt in seen_t:
            continue
        seen_l.add(kl)
        seen_t.add(kt)
        added.append(it)

    cutoff = now - timedelta(days=RETENTION_DAYS)
    for it in existing:
        it["date"] = it["date"] or now
    merged = [i for i in added + existing if i["date"] >= cutoff]
    merged.sort(key=lambda x: x["date"], reverse=True)
    write_rss(merged[:MAX_ITEMS], out, args.site_url, now)

    if args.added_out:
        Path(args.added_out).write_text(json.dumps(
            [{k: v for k, v in a.items() if k != "date"} for a in added],
            ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"Added {len(added)} items; feed now has {min(len(merged), MAX_ITEMS)} items", file=sys.stderr)
    return 0


# ---------- subcommand: slack ----------
def slack_escape(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def cmd_slack(args) -> int:
    url = os.environ.get("SLACK_WEBHOOK_URL", "")
    if not url:
        print("SLACK_WEBHOOK_URL not set; skipping Slack.", file=sys.stderr)
        return 0
    items = json.loads(Path(args.added).read_text(encoding="utf-8"))
    if not items:
        print("No new items; nothing posted to Slack.", file=sys.stderr)
        return 0

    today = datetime.now(timezone.utc).strftime("%b %d, %Y")
    blocks = [{"type": "header", "text": {"type": "plain_text", "text": f"AI news · {today}"}}]
    for it in items[:40]:  # Slack allows 50 blocks per message
        summary = it["summary"].split(" | Also covered by:")[0]
        blocks.append({"type": "section", "text": {"type": "mrkdwn", "text": (
            f"*<{it['link']}|{slack_escape(it['title'])}>*  _{slack_escape(it['source'])}_\n"
            f"{slack_escape(summary)}")[:2900]}})
    footer = f"{len(items)} new stories"
    if len(items) > 40:
        footer += f" (showing 40)"
    if args.feed_url:
        footer += f" · <{args.feed_url}|RSS feed>"
    blocks.append({"type": "context", "elements": [{"type": "mrkdwn", "text": footer}]})

    body = json.dumps({"text": f"AI news · {today}: {len(items)} new stories", "blocks": blocks}).encode()
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
        print(f"Slack: HTTP {resp.status}", file=sys.stderr)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)

    c = sub.add_parser("candidates")
    c.add_argument("--feed", default="docs/feed.xml")
    c.add_argument("--hours", type=int, default=36, help="only items newer than this")

    p = sub.add_parser("publish")
    p.add_argument("items", help="Claude's reply (JSON array), or candidates JSON with --raw-candidates")
    p.add_argument("--feed", default="docs/feed.xml")
    p.add_argument("--site-url", default="https://example.github.io/news-feed")
    p.add_argument("--added-out", help="write the newly added items here (for Slack)")
    p.add_argument("--raw-candidates", action="store_true")
    p.add_argument("--fallback-limit", type=int, default=40)

    s = sub.add_parser("slack")
    s.add_argument("added")
    s.add_argument("--feed-url", default="")

    args = ap.parse_args()
    return {"candidates": cmd_candidates, "publish": cmd_publish, "slack": cmd_slack}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
