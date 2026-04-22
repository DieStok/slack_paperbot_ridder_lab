# crawl4ai HPC Fallback — Research Report

**Research prompt:** crawl4ai + Playwright on an HPC cluster (SLURM, shared storage, no sudo). Install story, anti-bot realities for Cell/ScienceDirect/Science, clean metadata extraction from crawl4ai output, HPC-specific gotchas.

## 1. Installation & runtime

**Current install (v0.8.x, Jan 2026):**
```bash
pip install crawl4ai
crawl4ai-setup           # replaces manual `playwright install`
crawl4ai-doctor          # diagnoses missing libs/Python version
```
`crawl4ai-setup` wraps Playwright's browser download and runs OS-level checks. The browser binaries themselves do **not** need sudo — they land in `~/.cache/ms-playwright/` (redirectable via `PLAYWRIGHT_BROWSERS_PATH`). What needs sudo is `--with-deps` / `install-deps`, which apt-installs system libs (libnss3, libgbm1, libasound2, fonts-liberation, etc.).

**No-sudo path on the cluster:** skip `--with-deps` entirely. Provide the shared libs via conda instead:
```bash
conda install -c conda-forge nss nspr alsa-lib at-spi2-atk cups-libs \
  libxkbcommon libxcomposite libxdamage libxrandr mesa-libgbm pango \
  libdrm fontconfig dejavu-fonts
```
Chromium is not "bundled" in the wheel — Playwright downloads a pinned build on first run (so transfer nodes, not compute nodes, for the initial fetch). Use `playwright install chromium --only-shell` to skip the ~180 MB headful variant if you only need headless.

**API drift to know about (v0.4 → v0.8):** legacy kwargs (`css_selector`, `word_count_threshold`, `bypass_cache`) on `arun()` are removed — pass a `CrawlerRunConfig` instead. Cache flags unified under `CacheMode`. `WebScrapingStrategy` is now an alias for the lxml backend (BS4 impl removed). `result.tables` replaced `result.media['tables']`. Hooks are disabled by default on the Docker API (`CRAWL4AI_HOOKS_ENABLED`). `file://` URLs rejected from HTTP endpoints (LFI fix).

**If crawl4ai install fails, in order of sanity:**
1. **Patchright + BS4** — drop-in `from patchright.async_api import async_playwright`, ~67% headless-detection reduction vs vanilla Playwright, no extra install. Same system-lib requirements though.
2. **Scrapling's `StealthyFetcher`** — uses Patchright under the hood, one-liner API, good for rare fallbacks.
3. **Vanilla Playwright** — same Chromium binary crawl4ai would have used; skip the crawl4ai abstraction if you're just extracting `<meta name="citation_doi">`.

## 2. Anti-bot on Cell / ScienceDirect / Science

Cloudflare's 2025-2026 stack layers IP reputation, TLS/HTTP2 fingerprint, headers, JS challenge, and behavioral scoring. Vanilla crawl4ai (= vanilla Playwright) **will still 403** on cell.com and sciencedirect.com — the CDP leaks are detectable. What actually helps:

- `BrowserConfig(use_managed_browser=True, user_data_dir=...)` — persistent profile with real cookies is crawl4ai's single biggest win for scholarly sites. Create once interactively via `crwl profiles`, reference the path from the bot.
- Stealth mode (`BrowserConfig(stealth=True)`) + undetected mode — combine both.
- For serious Cloudflare: swap the backend for Patchright or run Camoufox.
- Residential proxies only if the cluster's egress IP gets flagged (the `/hpc/` submit-node IP is likely clean).

**There is no "known-good" public crawl4ai recipe for Elsevier.** Cell/ScienceDirect explicitly direct users to their TDM API (requires key) rather than scraping; Science uses Cloudflare + Akamai. **Ethical reality:** DOI-registered bibliographic data (title/authors/abstract) is free via **CrossRef** and **OpenAlex** APIs — no auth, no scraping, no TOS issue. If CrossRef+NCBI fail for a paper, **OpenAlex should be tier 3 before crawl4ai**. It covers Elsevier/Cell/Science abstracts where CrossRef omits them. That also answers the robots.txt question: don't fight it when a free structured endpoint exists.

## 3. Clean extraction

- Skip `result.markdown` (raw, noisy). Use **`result.markdown.fit_markdown`** from `PruningContentFilter(threshold=0.48, threshold_type="dynamic", min_word_threshold=5)` via `DefaultMarkdownGenerator`. On Nature/Cell this typically drops 10-30k tokens to ~1-3k.
- For publishers with stable HTML (Nature, PLOS, Frontiers, MDPI), **`JsonCssExtractionStrategy`** is mature and correct — target `meta[name=citation_title]`, `meta[name=citation_author]`, `meta[name=citation_doi]`, `meta[name=citation_abstract]`. Every major publisher emits Google Scholar `citation_*` meta tags. This is deterministic, free, and LLM-free. Reserve `LLMExtractionStrategy` + Pydantic for the long tail.
- Pre-trim before any LLM call: slice `fit_markdown` to the first 4-6k chars, or use `CrawlerRunConfig(css_selector="article, main, .abstract, [class*='abstract']")` to scope extraction server-side.

## 4. HPC / SLURM specifics

- **`/dev/shm`** is ~64 MB or absent on compute nodes → Chromium crashes. Launch with `--disable-dev-shm-usage` (or `BrowserConfig(extra_args=["--disable-dev-shm-usage", "--no-sandbox"])`). Request `--gres=tmpspace:5G` and point `$TMPDIR` there.
- **Sandbox:** user-namespace sandbox often blocked on HPC kernels → add `--no-sandbox`. No kernel caps needed with that flag.
- **Browser install location:** set `PLAYWRIGHT_BROWSERS_PATH=/hpc/compgen/users/dstoker/playwright-browsers` in the job script and at install time. Shared storage works; ~200 MB per browser. Do **not** put it in `~/` (5 GB quota).
- **Fonts:** headless Chromium without fontconfig fails silently on abstract rendering. Install dejavu/liberation via conda and set `FONTCONFIG_PATH` to the conda etc/fonts dir if `fc-list` is empty.
- Run crawl4ai under SLURM, not on hpcs05/06. Use `--cpus-per-task=2 --mem=4G --time=00:10:00` per call; Chromium cold-start is the dominant cost.

## Recommended architecture for the fallback

CrossRef → NCBI → **OpenAlex** → crawl4ai. Gate crawl4ai behind a feature flag, cache the `user_data_dir` profile under `/hpc/compgen/users/dstoker/`, and prefer `JsonCssExtractionStrategy` on `citation_*` meta tags before falling back to `fit_markdown` + LLM. The added OpenAlex tier will likely make crawl4ai invocations extremely rare, which is the right posture given the install and Cloudflare fragility.

## Sources
- [Crawl4AI Installation v0.8.x](https://docs.crawl4ai.com/core/installation/)
- [Crawl4AI Identity-Based Crawling](https://docs.crawl4ai.com/advanced/identity-based-crawling/)
- [Crawl4AI CHANGELOG](https://github.com/unclecode/crawl4ai/blob/main/CHANGELOG.md)
- [Crawl4AI v0.8.0 release notes](https://github.com/unclecode/crawl4ai/blob/main/docs/blog/release-v0.8.0.md)
- [Playwright Browsers docs](https://playwright.dev/python/docs/browsers)
- [Patchright (undetected Playwright)](https://github.com/Kaliiiiiiiiii-Vinyzu/patchright)
- [Scrapling StealthyFetcher](https://www.scrapingbee.com/blog/scrapling-adaptive-python-web-scraping/)
- [Chromium `--disable-dev-shm-usage` issue](https://github.com/puppeteer/puppeteer/issues/1834)
- [CrossRef REST API](https://www.crossref.org/documentation/retrieve-metadata/rest-api/)
- [Elsevier TDM FAQ](https://www.elsevier.com/about/policies-and-standards/text-and-data-mining/faq)

## Relevant project paths
- `/hpc/compgen/projects/slackbot_fyi_papers_info/slackbot_fyi_papers_info/slack-paper-bot/src/extractors/` — where a `crawl4ai_extractor.py` fallback would live
- `/hpc/compgen/projects/slackbot_fyi_papers_info/slackbot_fyi_papers_info/slack-paper-bot/src/utils/http_client.py` — current HTTP layer; add an OpenAlex tier here before crawl4ai
- `/hpc/compgen/users/dstoker/` — correct location for `playwright-browsers/` and `user_data_dir` profile (not `~/`)
