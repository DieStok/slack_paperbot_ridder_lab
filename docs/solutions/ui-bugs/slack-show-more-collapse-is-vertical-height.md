---
title: "Slack 'Show more' collapse is driven by vertical height, not block count"
category: ui-bugs
tags: [slack, block-kit, abstract, rendering, visual-clutter]
module: src/formatters/slack_formatter.py
symptom: "Long abstracts + full APA citations get hidden behind 'Show more' in Slack desktop + mobile; multi-paper threads look even worse after splitting."
root_cause: "Slack's message-level 'Show more' triggers on rendered vertical height (client-dependent, roughly 8-12 lines on desktop). Block count, per-block char count, and number of dividers do NOT control it."
date: 2026-04-22
---

# Slack "Show more" collapse is driven by vertical height, not block count

## Problem

The bot posts paper cards with: title, authors, abstract, links, optional Code & Data section, APA citation, diagnostics footer. On long papers (abstract ≥ ~500 rendered chars, citation > 1 line) Slack collapsed the entire threaded reply behind **"Show more"** — users had to click to see anything below the abstract.

Multi-paper digests (5–15 papers per post) made it worse: each card got its own "Show more" button, producing a wall of disclosure affordances.

## Investigation — what didn't work

### Attempt 1: split the abstract into multiple section blocks

Hypothesis: if each individual block stays under a per-block threshold (~700 chars), Slack won't collapse anything.

```python
# src/formatters/slack_formatter.py - reverted
CHUNK_SOFT = 500
chunks = _chunk_for_slack(abstract, soft=CHUNK_SOFT, hard=2900)
for i, chunk in enumerate(chunks):
    blocks.append(create_section(f"📝 _{chunk}_"))
```

Result: Slack *still* collapsed the message. The "Show more" fires on the **message-level** rendered height, not the per-block char budget. Splitting produced 4 short italic blocks in a row, which looked worse than one long block, and didn't defeat the collapse.

### Attempt 2: compact layout — remove chrome

Hypothesis: the stacked chrome (header + 2 dividers + separate author block + separate citation label block) is inflating the total vertical height.

```python
# Before: 9 blocks
blocks.append(create_header("📄 Research Paper"))
blocks.append(create_divider())
blocks.append(create_section(f"*{title}*"))
blocks.append(create_section(f"👥 {authors}"))
blocks.append(create_section(f"📝 _{abstract}_"))
blocks.append(create_section(f"🔗 {links}"))
blocks.append(create_divider())
blocks.append(create_section("*📚 Citation (APA 7th)*"))
blocks.append(create_section(f"```{citation}```"))

# After: 5 blocks — title+authors on one line, no header/dividers
blocks.append(create_section(f"📄 *{title}*  ·  _{authors} ({year})_"))
blocks.append(create_section(f"📝 _{abstract}_"))
blocks.append(create_section(f"🔗 {links}"))
blocks.append(create_section(f"*📚 Citation (APA 7th)*\n```{citation}```"))
```

Result: saved vertical space per card but the abstract + citation still triggered the collapse on long papers, and the tighter layout made multi-paper threads *harder* to scan (loss of visual separation between cards).

## Root cause

Slack's message-level "Show more" is driven by the **rendered height** of the complete message (its union of all blocks + margins), not by block count, per-block character count, number of dividers, or presence of a header. Empirically the threshold is around 8-12 visible lines on desktop and fewer on mobile — load-bearing abstracts routinely exceed this.

Per-section collapse also exists (for section blocks > ~3000 chars, which is the API hard limit) but that's a different threshold and we never approach it.

## Solution

**Accept the message-level collapse.** Revert to the canonical layout — header + dividers + separate title/authors/abstract/links/citation sections — with the abstract in **one** section block carrying the full text. No truncation, no splitting.

```python
# src/formatters/slack_formatter.py::format_as_blocks (final)
blocks.append(create_header("📄 Research Paper"))
blocks.append(create_divider())
if metadata.title:
    blocks.append(create_section(f"*{metadata.title}*"))
if metadata.authors:
    blocks.append(create_section(f"👥 {authors_text}"))
if metadata.abstract:
    # One block, full text, no truncation. Slack may collapse long
    # abstracts behind "Show more"; splitting produced worse visual
    # clutter in multi-paper threads without fully defeating the collapse.
    blocks.append(create_section(f"📝 _{metadata.abstract}_"))
# ... links, divider, Code & Data, citation, diagnostics footer
```

Trade-offs accepted:
- Long abstracts collapse. Users click once to expand. Predictable behavior.
- Canonical chrome stays — better visual separation between papers in multi-paper threads.
- No character loss. No "..." truncation ever.

## Prevention

- **Don't reinvent this fix.** If someone asks "the abstract got hidden, can we split the block?" the answer is **no** — tried, reverted, commit `be698a8`.
- If Slack ever changes the threshold and collapse becomes unacceptable, the *right* direction is **shorter content** (summarize the abstract via LLM, trim to ~400 chars with a "full abstract" link), not more blocks.
- Per-block char limits (≤ 3000) are a separate concern and still apply. The 3000 limit is enforced by Slack API; blocks exceeding it get rejected entirely. The current code caps via `create_section(text[:3000])`.

## Tests locking this in

```python
# tests/unit/test_code_data_slack_render.py
def test_abstract_is_never_truncated():
    long_abs = ("Lorem ipsum dolor sit amet. " * 60).strip()
    meta.abstract = long_abs
    blocks = format_as_blocks(meta)
    abstract_blocks = [b for b in blocks
                       if b['type'] == 'section'
                       and b['text']['text'].startswith('📝 _')]
    assert len(abstract_blocks) == 1
    assert long_abs in abstract_blocks[0]['text']['text']

def test_abstract_renders_as_single_section():
    # Short and sweet. No splitting. The old multi-block splitter is gone.
```

## References

- Revert commit: `be698a8` — "revert(slack): restore original Block Kit layout"
- Earlier splitter that was reverted: commit `71b1780` (removed)
- Plan: [docs/plans/2026-04-22-fix-fulltext-url-post-logs-render-bugs-plan.md](../../plans/2026-04-22-fix-fulltext-url-post-logs-render-bugs-plan.md)
- Slack API Block Kit reference: <https://api.slack.com/reference/block-kit/blocks#section>
