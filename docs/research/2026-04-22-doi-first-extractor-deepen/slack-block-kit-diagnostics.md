# Slack Block Kit Diagnostics Footer: Research Report

**Research prompt:** Adding a "diagnostics" footer to Block Kit messages (which extraction path, total time, DOI, LLM token counts, artifact paths). Coverage: which block type, rendering conventions, threading, privacy/noise tradeoffs, HTML rendering for dry-run.

## 1. Block Types for De-emphasized Metadata

**`context` block** is purpose-built for this use case:
- Up to **10 elements** (mix of `image` and `mrkdwn`/`plain_text`)
- Text elements: **max 3000 chars each**, rendered at ~smaller font size with muted gray color
- Images: 16x16 rendered, must be hosted URLs (no uploads)
- Source: https://api.slack.com/reference/block-kit/blocks#context

**Alternatives considered:**
- `section` + italic (`_text_`): same font size as body, defeats the "de-emphasized" goal
- `divider` + `context`: the extra divider is typically noise for 1-3 lines; skip it unless the main message is visually dense

**Recommendation:** Single `context` block at the end. It's the canonical Slack pattern for footer metadata (timestamps, sources, build info).

## 2. Rendering Conventions

- **Emoji shortcodes** (`:stopwatch:`, `:robot_face:`) still render in context blocks as of 2026 via standard mrkdwn processing. Custom workspace emoji also resolve.
- **mrkdwn subset in context**: bold (`*x*`), italic (`_x_`), strike (`~x~`), inline code (`` `x` ``), code blocks (```` ``` ````), links (`<url|label>`), emoji. **Excluded/unreliable**: block quotes (`>`) render but look odd at small size; lists render but spacing is cramped.
- **Limits risk**: 50 blocks/message, 3000 chars/text element. A 1-3 line diagnostic footer is far below limits. Only risk: if you're already near 50 blocks (unlikely for paper metadata, typically 5-10 blocks).

Source: https://api.slack.com/reference/surfaces/formatting

## 3. Threading Semantics

- Threaded replies with context footers don't affect unread counts or thread subscription behavior — context blocks are first-class content.
- **Separate diagnostic message not recommended** as default: doubles notifications, clutters the thread. Only split if diagnostics regularly exceed ~3 lines or include verbose stack traces.
- For the paper bot's threaded reply pattern, a single message with trailing `context` is the clean choice.

## 4. Privacy/Noise Best Practices

Common regrets teams report:
- **Signal dilution**: every message has 2 extra lines users learn to ignore, then miss real errors buried in the same footer style
- **Timing noise**: "took 1.2s" is rarely useful to readers; it's a developer concern
- **Token counts leak cost info** into public channels

**Preferred pattern**: overflow menu (`overflow` block element) or a small "details" button (`actions` block with `button`) that triggers an **ephemeral message** via `response_url` — visible only to the requester, no channel noise. Pair with logs/artifacts for persistent debugging.

Source: https://api.slack.com/interactivity/handling#message_responses

**Pragmatic middle ground**: show only `DOI + extraction path` in always-visible context (useful to readers for trust); hide timing/tokens/artifacts behind a button.

## 5. Block Kit JSON → HTML for Dry-Run

- **`slack-block-builder`** (npm, Raymond Kelly) — authoring, not rendering.
- **`slack-block-kit-renderer`** / **`@slack-wrench/blocks-to-html`** — community renderers, partial fidelity (sections, context, dividers, buttons as static). Actions/overflow render as disabled.
- **Block Kit Builder** (https://app.slack.com/block-kit-builder) — official preview, not embeddable.

**Fidelity vs effort**: no library achieves pixel-perfect Slack rendering (theme, emoji server, unfurl cards all differ). For dry-run artifacts, `@slack-wrench/blocks-to-html` + minimal CSS mimicking Slack's gray context styling is ~90% fidelity for <1 day of work. Alternative: render your `PaperMetadata` dataclass directly to HTML with a Jinja template keyed to the same fields — skip Block Kit JSON as the intermediate, higher fidelity to your intent, and decouples dry-run from Slack's evolving spec.

**Recommendation for this codebase**: given `formatters/slack_formatter.py` already builds blocks, add a parallel `formatters/html_formatter.py` that consumes `PaperMetadata` directly rather than re-parsing Block Kit JSON.
