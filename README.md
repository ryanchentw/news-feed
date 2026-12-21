# News feeds

Each folder in `topics/` becomes one RSS feed on GitHub Pages. One generic engine (`engine.py`) runs them all.

| Feed | URL | What |
|---|---|---|
| AI news | `https://ryanchentw.github.io/news-feed/ai.xml` | Daily at 08:00 Taipei: RSS sources, then `claude -p` merges duplicate stories, drops noise, adds missed news via web search, and writes summaries with a category tag. |
| Hacker News Picks | `https://ryanchentw.github.io/news-feed/hn.xml` | Every 3 hours: score snapshots; live top 15 ranked by points + momentum + Claude's quality rating (with discussion highlights). Daily at 08:00: "Yesterday's Top 10" digest. |

## Layout

```
main                         gh-pages (generated; force-pushed as one commit each run)
├── engine.py                ├── index.html
├── run.sh                   ├── ai.xml
├── topics/                  ├── hn.xml
│   ├── ai/topic.json        └── data/<topic>/memory.json   ← the only memory between runs
│   ├── ai/prompt.md
│   ├── hn/topic.json
│   └── hn/prompt.md
└── .github/workflows/daily.yml   (every 3h; the engine decides which topics are due)
```

Per topic: collect → dedup against memory → (track scores) → `claude -p` → rank → publish → Slack.
If `claude -p` fails, the raw items are published instead.

## Add a topic

Copy `topics/ai/` to `topics/<slug>/`, edit `topic.json` (sources, `feed`, schedule) and `prompt.md`.
The new feed shows up on `index.html` at the next run.

`topic.json` keys: `title`, `description`, `feed`, `language` (`en`, or `zh-TW` for Traditional Chinese summaries), `timezone`,
`schedule` (`daily@HH:MM` or `every Nh`), `sources` (`rss` with optional `filter` regex, or `hn`),
`categories`, `claude` (`tools`, `max_turns`, `timeout_min`), `retention_days`, `slack` (`new`/`digest`/`off`),
`slack_webhook_env`; curated topics: `window_hours`, `max_items`; tracked topics: `track_scores`, `live`, `digest`.

## Setup

1. Secret `CLAUDE_CODE_OAUTH_TOKEN`: run `claude setup-token` locally (uses your Claude subscription).
2. Secret `SLACK_WEBHOOK_URL` (optional): a Slack Incoming Webhook.
3. Actions → "News feeds" → Run workflow with **force** on. This creates the `gh-pages` branch.
4. Settings → Pages → Deploy from branch `gh-pages`, folder `/ (root)`.

Optional: set `CLAUDE_MODEL` in the workflow to pin a model.

Run locally: `SITE_URL=https://ryanchentw.github.io/news-feed ./run.sh --force` (writes into `./site`).
