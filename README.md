# Daily AI News feed

Every day a GitHub Action runs `run.sh`, which:

1. fetches AI news from RSS sources (`build_feed.py candidates`),
2. asks `claude -p` to merge duplicate stories, drop off-topic items, add missed news via web search, and summarize,
3. merges the result into `docs/feed.xml` (served by GitHub Pages),
4. posts the day's new stories to Slack.

If `claude -p` fails, the raw RSS items are published instead.

## Setup

- Secret `CLAUDE_CODE_OAUTH_TOKEN`: run `claude setup-token` locally.
- Secret `SLACK_WEBHOOK_URL` (optional): a Slack Incoming Webhook URL.
- Settings → Pages: deploy from branch `main`, folder `/docs`.
- Optional env in the workflow: `CLAUDE_MODEL`, `MAX_STORIES` (default 25).

Run locally: `SITE_URL=https://<user>.github.io/news-feed ./run.sh`
