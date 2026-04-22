"""Render PaperMetadata + ChainTrace to a self-contained HTML block.

Used by the dry-run report (`src/dryrun/`). We deliberately render directly
from `PaperMetadata` rather than post-process the Block Kit JSON — higher
fidelity to intent, and decoupled from Slack's Block Kit spec drift.
"""

from __future__ import annotations

import html
from typing import Optional

from ..diagnostics import ChainTrace
from ..formatters.citation_formatter import format_apa_citation
from ..models.paper_metadata import PaperMetadata


_CSS = """
:root {
  color-scheme: dark light;
  --bg: #0f1216;
  --card-bg: #181c23;
  --fg: #d7dde5;
  --muted: #7f8894;
  --accent: #7aa8ff;
  --hit: #56b37a;
  --miss: #b3884a;
  --error: #d15a65;
  --skip: #6c7483;
}
* { box-sizing: border-box; }
body {
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
  background: var(--bg);
  color: var(--fg);
  margin: 0; padding: 24px 40px;
  line-height: 1.45;
  font-size: 14px;
}
h1 { font-weight: 600; margin: 0 0 4px 0; }
h2 { font-weight: 600; margin: 24px 0 8px 0; color: var(--muted); font-size: 16px; letter-spacing: 0.03em; text-transform: uppercase; }
.card {
  background: var(--card-bg);
  border-radius: 8px;
  padding: 18px 22px;
  margin-bottom: 18px;
  border: 1px solid #20262f;
}
.card .parent {
  font-size: 12px;
  color: var(--muted);
  border-left: 2px solid #2a303a;
  padding-left: 10px;
  margin-bottom: 12px;
  white-space: pre-wrap;
}
.title { font-size: 16px; font-weight: 600; margin: 0 0 4px 0; color: var(--fg); }
.authors { color: var(--muted); margin-bottom: 10px; }
.abstract {
  background: #14181f;
  border-radius: 6px;
  padding: 10px 14px;
  margin: 8px 0;
  white-space: pre-wrap;
  color: #c0c6d0;
  font-size: 13px;
}
.links a { color: var(--accent); text-decoration: none; margin-right: 12px; font-size: 13px; }
.citation { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 12px; color: #a8b0bd; margin-top: 8px; white-space: pre-wrap; }
details { margin-top: 12px; color: var(--muted); font-size: 12px; }
details summary { cursor: pointer; outline: none; }
.chain {
  margin-top: 6px;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
}
.step { margin-right: 10px; }
.step.hit { color: var(--hit); }
.step.miss { color: var(--miss); }
.step.error { color: var(--error); }
.step.skip { color: var(--skip); }
.pill {
  display: inline-block;
  padding: 1px 8px;
  border-radius: 10px;
  background: #20262f;
  color: var(--muted);
  font-size: 11px;
  margin-right: 6px;
}
.pill.post  { background: #2a3c2d; color: #8fd6a1; }
.pill.skip  { background: #3b3125; color: #d8b185; }
.pill.fail  { background: #3d242a; color: #e09aa0; }
.summary-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
  gap: 12px;
  margin-bottom: 24px;
}
.summary-grid .stat {
  background: var(--card-bg);
  border: 1px solid #20262f;
  border-radius: 6px;
  padding: 10px 14px;
}
.summary-grid .stat .n { font-size: 24px; font-weight: 600; }
.summary-grid .stat .k { color: var(--muted); font-size: 12px; text-transform: uppercase; letter-spacing: 0.05em; }
.upgrade { font-size: 12px; background: #2a2437; border: 1px solid #3a3254; color: #c9bdfa; padding: 6px 10px; border-radius: 4px; margin-bottom: 6px; }
.upgrade code { background: #1a1628; padding: 1px 4px; border-radius: 3px; }
.code-data { background: #161a22; border: 1px solid #222833; border-radius: 6px; padding: 10px 14px; margin: 10px 0; font-size: 13px; }
.code-data-head { color: var(--fg); font-weight: 600; margin-bottom: 4px; }
.code-data-section { margin: 4px 0 0 0; }
.code-data-section ul { margin: 4px 0 0 20px; padding: 0; }
.code-data-section li { margin: 2px 0; }
.code-data-section a { color: var(--accent); text-decoration: none; word-break: break-all; }
pre.raw { background: #11141a; padding: 10px; border-radius: 4px; overflow-x: auto; font-size: 11px; color: #a1a8b2; }
"""


def render_card(
    *,
    message_ts: str,
    message_permalink: Optional[str],
    parent_text_preview: str,
    meta: Optional[PaperMetadata],
    trace: ChainTrace,
    would_post: bool,
    skip_reason: Optional[str] = None,
) -> str:
    """Render one candidate-message card as an HTML string."""
    pill = (
        '<span class="pill post">WOULD POST</span>' if would_post
        else f'<span class="pill skip">SKIP</span>'
    )
    reason = f' <span class="pill fail">{html.escape(skip_reason)}</span>' if skip_reason else ''

    parent_html = html.escape(parent_text_preview) if parent_text_preview else '<em>(no text)</em>'
    permalink_html = (
        f'<a href="{html.escape(message_permalink)}" target="_blank">Open in Slack</a>'
        if message_permalink else ''
    )

    meta_html = (
        _render_metadata_block(meta)
        if meta is not None
        else '<div class="authors"><em>No paper resolved.</em></div>'
    )

    # ChainTrace step line
    steps_html = ' '.join(
        f'<span class="step {html.escape(s.outcome)}">{html.escape(s.step)}:{html.escape(s.outcome)}'
        f'<span style="color:#555"> ({s.duration_s:.2f}s)</span></span>'
        for s in trace.steps
    )

    summary_line = (
        html.escape(trace.short_summary())
        if trace.producing_step is not None else
        f'No metadata resolved · {trace.total_s:.1f}s'
    )

    # LLM / GPU / token line — only when the LLM fired.
    llm_line = trace.llm_line()
    llm_html = (
        f'<div class="authors">🤖 {html.escape(llm_line)}</div>'
        if llm_line else ''
    )

    # Any hard errors collected during extraction — never silent.
    errors_html = ''
    if trace.errors:
        items = ''.join(
            f'<div class="upgrade" style="background:#3d242a;border-color:#4a2f36;color:#e09aa0;">'
            f'⚠ {html.escape(e)}</div>' for e in trace.errors
        )
        errors_html = f'<div style="margin-top:8px">{items}</div>'

    return f'''
<div class="card">
  <div style="display:flex; justify-content:space-between; align-items:center;">
    <div>{pill}{reason}
      <span class="pill">ts {html.escape(message_ts)}</span>
      {permalink_html}
    </div>
    <div class="authors">{html.escape(summary_line)}</div>
  </div>
  {llm_html}
  {errors_html}
  <div class="parent">{parent_html}</div>
  {meta_html}
  <details>
    <summary>Chain trace ({len(trace.steps)} steps, {trace.total_s:.2f}s total)</summary>
    <div class="chain">{steps_html}</div>
  </details>
</div>
'''


def _render_metadata_block(meta: PaperMetadata) -> str:
    authors_short = ', '.join(meta.authors[:4])
    if len(meta.authors) > 4:
        authors_short += f' … (+{len(meta.authors) - 4} more)'
    date_str = f' · {html.escape(meta.publication_date)}' if meta.publication_date else ''
    pub_str = f' · {html.escape(meta.publisher.title())}' if meta.publisher else ''

    links_html_parts = []
    if meta.doi:
        links_html_parts.append(
            f'<a href="https://doi.org/{html.escape(meta.doi)}" target="_blank">doi.org/{html.escape(meta.doi)}</a>'
        )
    if meta.arxiv_id:
        links_html_parts.append(
            f'<a href="https://arxiv.org/abs/{html.escape(meta.arxiv_id)}" target="_blank">arXiv:{html.escape(meta.arxiv_id)}</a>'
        )
    if meta.url:
        links_html_parts.append(f'<a href="{html.escape(meta.url)}" target="_blank">Source</a>')

    citation = format_apa_citation(meta) if meta.is_valid() else ''

    # Code & Data mirror — renders when external_links is non-empty
    code_data_html = _format_code_data_html(meta)

    return f'''
  <div class="title">{html.escape(meta.title or "(no title)")}</div>
  <div class="authors">{html.escape(authors_short)}{date_str}{pub_str}</div>
  <div class="abstract">{html.escape(meta.abstract or "(no abstract)")}</div>
  <div class="links">{"".join(links_html_parts)}</div>
  {code_data_html}
  <div class="citation">{html.escape(citation)}</div>
'''


def _format_code_data_html(meta: PaperMetadata) -> str:
    """HTML mirror of the Slack Code & Data section."""
    links = getattr(meta, 'external_links', []) or []
    if not links:
        return ''
    code = [l for l in links if l.kind == 'code']
    data = [l for l in links if l.kind == 'data']
    parts: list[str] = [
        '<div class="code-data"><div class="code-data-head">🔧 Code &amp; Data</div>'
    ]
    if code:
        parts.append('<div class="code-data-section"><b>Code:</b><ul>')
        for l in code:
            parts.append(
                f'<li><a href="{html.escape(l.url)}" target="_blank">{html.escape(l.url)}</a>'
                f'  <span style="color:var(--muted); font-size:11px">({html.escape(l.platform)})</span></li>'
            )
        parts.append('</ul></div>')
    if data:
        parts.append('<div class="code-data-section"><b>Data:</b><ul>')
        for l in data:
            lbl = f' &mdash; {html.escape(l.label)}' if l.label else ''
            parts.append(
                f'<li><a href="{html.escape(l.url)}" target="_blank">{html.escape(l.url)}</a>{lbl}'
                f'  <span style="color:var(--muted); font-size:11px">({html.escape(l.platform)})</span></li>'
            )
        parts.append('</ul></div>')
    parts.append('</div>')
    return ''.join(parts)


def render_page(
    *,
    title: str,
    generated_at: str,
    channel_name: str,
    lookback_hours: int,
    total_messages: int,
    candidates: int,
    would_post: int,
    skipped: int,
    upgrades_html: str,
    cards_html: str,
) -> str:
    """Wrap card fragments in the full HTML document."""
    return f'''<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>{html.escape(title)}</title>
<style>{_CSS}</style>
</head>
<body>
  <h1>Paper-bot dry-run</h1>
  <div class="authors">{html.escape(generated_at)} · channel <code>{html.escape(channel_name)}</code> · lookback {lookback_hours}h</div>

  {upgrades_html}

  <div class="summary-grid">
    <div class="stat"><div class="n">{total_messages}</div><div class="k">messages scanned</div></div>
    <div class="stat"><div class="n">{candidates}</div><div class="k">paper candidates</div></div>
    <div class="stat"><div class="n">{would_post}</div><div class="k">would post</div></div>
    <div class="stat"><div class="n">{skipped}</div><div class="k">skipped</div></div>
  </div>

  <h2>Candidates</h2>
  {cards_html}

</body>
</html>
'''


def render_upgrades(upgrades) -> str:
    """Render the top-of-page "Environment" panel listing outdated deps."""
    if not upgrades:
        return ''
    rows = []
    for u in upgrades:
        rows.append(
            f'<div class="upgrade">'
            f'⬆ <b>{html.escape(u.package)}</b> '
            f'{html.escape(u.installed_version)} → {html.escape(u.latest_version)} '
            f'({html.escape(u.source)}) — <code>{html.escape(u.upgrade_cmd)}</code>'
            f'</div>'
        )
    return '<h2>Upgrades available</h2>\n' + '\n'.join(rows)
