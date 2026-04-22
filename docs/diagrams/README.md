# Diagrams

Mermaid diagrams of the bot's architecture. All render natively on GitHub and in any viewer that supports mermaid (VS Code preview, Obsidian, mkdocs-material, Slack's code-block preview, etc).

| File | What |
|---|---|
| [01-system-overview.md](01-system-overview.md) | Top-level flow: Slack → url_processor → extractors → Slack reply |
| [02-doi-first-chain.md](02-doi-first-chain.md) | Locator → Resolver → Enricher chain; legacy + fallback side-paths |
| [03-code-data-enricher.md](03-code-data-enricher.md) | Code & Data link discovery, validation, labeling |
| [04-fallback-chain.md](04-fallback-chain.md) | crawl4ai + Ollama LLM metadata fallback |
| [05-multi-paper-post.md](05-multi-paper-post.md) | URL ordering, cap, layout dispatch, threaded posting |
| [06-module-dependencies.md](06-module-dependencies.md) | Package-level import graph |
| [07-dispatcher-worker.md](07-dispatcher-worker.md) | State transitions + dispatcher/worker flows for the sbatch-per-message model |

## Render to static images (optional)

The markdown files are self-contained and render everywhere. If you want PNG/SVG exports (e.g. to embed in slides):

```bash
# One-off via npx (downloads ~200 MB of puppeteer chromium on first run)
npx -p @mermaid-js/mermaid-cli mmdc -i docs/diagrams/01-system-overview.md -o docs/diagrams/01-system-overview.png

# Render all of them
for f in docs/diagrams/0*.md; do
    out="${f%.md}.png"
    npx -p @mermaid-js/mermaid-cli mmdc -i "$f" -o "$out"
done
```

On the HPC, `mmdc` needs a chromium binary reachable — point it at the repo-local Playwright one if needed:

```bash
PUPPETEER_EXECUTABLE_PATH="$(pwd)/browsers/chromium-*/chrome-linux64/chrome" \
  npx -p @mermaid-js/mermaid-cli mmdc -i docs/diagrams/02-doi-first-chain.md -o out.png
```
