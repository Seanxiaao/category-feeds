# category-feeds

Turns engineering blog sections that have no RSS feed into RSS feeds, rebuilt daily by GitHub Actions.

| Feed | Source | How |
|---|---|---|
| `feeds/discord-engineering.xml` | https://discord.com/category/engineering | scrapes the category page |
| `feeds/stripe-dev-engineering.xml` | https://stripe.dev/blog/topic/engineering | scrapes the category page |
| `feeds/openai-engineering.xml` | https://openai.com/news/rss.xml | keeps only items with category `Engineering` |

## Setup (about 5 minutes)

1. Create a new **public** repository on GitHub (for example `category-feeds`). It has to be public so your RSS reader can fetch the feed files without a login.
2. Upload everything in this folder, keeping the folder structure (including `.github/workflows/build-feeds.yml`).
3. In the repository, open **Settings → Actions → General → Workflow permissions**, choose **Read and write permissions**, and save. The workflow needs this to commit the updated feeds.
4. Open the **Actions** tab, pick **Build category feeds**, and click **Run workflow** once. After it finishes (about a minute), the `feeds/` folder will have three `.xml` files.
5. Subscribe to these in your reader (replace `<user>` and `<repo>`):

   ```
   https://raw.githubusercontent.com/<user>/<repo>/main/feeds/discord-engineering.xml
   https://raw.githubusercontent.com/<user>/<repo>/main/feeds/stripe-dev-engineering.xml
   https://raw.githubusercontent.com/<user>/<repo>/main/feeds/openai-engineering.xml
   ```

After that it runs by itself every day at 14:17 UTC (6:17 AM Pacific).

## Behaviour

- **First run:** each feed gets the 10 newest posts. Older posts are remembered as seen, so they never show up later as "new".
- **Later runs:** only posts that appeared since the last run are added. Each feed keeps the 50 newest.
- **Feed items** carry the title, link, publish date and the page's own description. Open the link to read the full post.
- **Politeness:** respects `robots.txt`, waits at least 2 seconds between requests to one site, retries failures with backoff.
- **If a site blocks the request or changes its layout** so no links match, that feed is left unchanged and the Actions run shows a yellow warning. The other feeds still update. The run is marked failed only if all three sources fail.

## Adding a source

Add an entry to `sources.json`:

```json
{
  "id": "example-engineering",
  "title": "Example Engineering",
  "listing_url": "https://example.com/blog/category/engineering",
  "link_pattern": "^https://example\\.com/blog/[a-z0-9][a-z0-9.-]*$"
}
```

`link_pattern` is a regular expression that article URLs (after removing query strings, fragments and trailing slashes) must match. For a site whose full RSS feed has category tags, use `"type": "feed_category"` with `feed_url` and `categories` instead (see the OpenAI entry).

## Running locally

```bash
pip install -r requirements.txt
python -m pytest -q
python scraper/category_feeds.py
```
