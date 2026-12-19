# Rarissima

Rarissima — Latin for roughly “the rarest things” — is a minimal static ledger of rare, cryptic, rediscovered, and newly described insect research. It collects public entomology RSS and Atom feeds (and PubMed, when the host allows it) and presents them as a short research journal: titles, sources, dates, excerpts, and a link to the original paper or story.

**Live site:** [https://btzona.github.io/rarissima/](https://btzona.github.io/rarissima/)

Headlines and excerpts stay with their publishers. Each card links out.

## Weekly refresh

Article updates wait for review. [`.github/workflows/weekly-refresh.yml`](.github/workflows/weekly-refresh.yml) runs `python3 fetch.py` every Wednesday at 12:00 UTC (5:00 AM Arizona time, America/Phoenix, which stays UTC-7) and when started by hand (`workflow_dispatch`). If the article list changed, it force-updates the `weekly-refresh` branch from `main` and opens or updates a pull request titled `Weekly article refresh (YYYY-MM-DD)`. The pull request body lists each new article. Nothing from that run is published until the pull request is merged.

[`.github/workflows/pages.yml`](.github/workflows/pages.yml) deploys the files already committed on `main`. It runs on every push to `main` and on `workflow_dispatch`. It does not run `fetch.py`, so a design or code merge publishes the reviewed ledger and does not pull in new articles.

The deploy copies `index.html`, `css/`, `js/`, `data/`, `rss.xml`, and the other public files into a static bundle, then publishes that bundle with the official GitHub Pages actions (`configure-pages`, `upload-pages-artifact`, `deploy-pages`).

The weekly pull request needs **Settings → Actions → General → Allow GitHub Actions to create and approve pull requests**. A pull request opened by GitHub Actions does not start other workflows. Merging it is a push to `main`, and that push deploys the reviewed ledger.

A feed that fails is logged and skipped. PubMed often blocks GitHub-hosted runners and returns an HTML warning instead of XML; that does not fail the build. If a run collects no articles at all, `fetch.py` leaves the existing `data/articles.json` in place and exits successfully.

When a run does collect articles, it merges them into the ledger instead of replacing it. Europe PMC supplies older new-species and cryptic-insect papers, month by month, so the shelf keeps reaching back to April 2026. Duplicates collapse on DOI or title. The file is capped at 1,000 articles, and that cap reserves space for the earlier papers rather than keeping only this week's headlines. The page groups entries by month and offers “Show earlier specimens” so a longer archive stays readable.

`configure-pages` is called with `enablement: true`. The workflow’s `GITHUB_TOKEN` cannot create a Pages site (that needs a personal access token, or a GitHub App with `administration:write` and `pages:write`). If this repository has never had Pages turned on, open **Settings → Pages → Build and deployment → Source** and choose **GitHub Actions** once. After that, this workflow can deploy on its own. The site is served from the `/rarissima/` project path; asset and data URLs in the page are relative (`css/style.css`, `js/app.js`, `data/articles.json`), so they resolve under that path.

## Refresh locally

From the repository root (Python 3, standard library only):

```bash
python3 fetch.py
python3 -m http.server 8765
```

Open [http://127.0.0.1:8765/](http://127.0.0.1:8765/).

The same commands are `npm run fetch` and `npm run serve`.

To check the GitHub Pages subpath on your machine, serve a parent directory:

```bash
mkdir -p /tmp/pages-sim
ln -sfn "$PWD" /tmp/pages-sim/rarissima
python3 -m http.server 8765 --directory /tmp/pages-sim
```

Then open [http://127.0.0.1:8765/rarissima/](http://127.0.0.1:8765/rarissima/).

## Layout

| Path | Role |
|------|------|
| `index.html` | Page shell |
| `about.html` | What the index covers and how items are chosen |
| `404.html` | Branded missing page |
| `css/style.css` | Instrument layout, type, and color |
| `css/fonts/` | Self-hosted Instrument Sans |
| `img/og.png` | Share image, 1200×630 |
| `img/favicon.svg` | Icon |
| `js/app.js` | Loads `data/articles.json`, filters, search, month groups |
| `rss.xml`, `sitemap.xml`, `robots.txt` | Feed and crawl files, rewritten when the ledger is |
| `fetch.py` | Feed fetch, cleaning, and Europe PMC backfill. Not deployed. |
| `data/articles.json` | Article ledger. The site reads this file in the browser. |

`fetch.py` writes titles, sources, dates, excerpts, outbound links, any detected species names, a `rare` flag, and a per-feed status list. Screenshots or a `previews/` folder, if you add them later, are not part of the Pages artifact.

## Design

Pure black, white text, cool gray secondary text (`#c9ced6`), and one accent, electric blue (`#2f7bff`). Type is Instrument Sans, self-hosted. The page is a large wordmark, text tabs with counts, and a dense month-by-month table of papers. Asset paths are relative, so the same files work under `/rarissima/` and at a future domain root. Canonical and share URLs currently point at `https://btzona.github.io/rarissima/`. Nothing is republished in full.
