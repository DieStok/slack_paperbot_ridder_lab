"""When diagnostic_output is true, format_as_blocks appends a context footer."""

from __future__ import annotations

from src.diagnostics import ChainTrace, UpgradeAvailable
from src.formatters.slack_formatter import format_as_blocks
from src.models.paper_metadata import PaperMetadata


def _fake_meta() -> PaperMetadata:
    return PaperMetadata(
        title="An Interesting Paper",
        authors=["Alice Bernstein", "Bob Chen"],
        abstract="We show it works.",
        doi="10.1038/s41586-026-10326-9",
        url="https://doi.org/10.1038/s41586-026-10326-9",
        publisher="nature",
        publication_date="2026-03-15",
    )


def _fake_trace(upgrades=None) -> ChainTrace:
    t = ChainTrace(url="https://doi.org/10.1038/s41586-026-10326-9")
    t.identifier_kind = "doi"
    t.identifier_value = "10.1038/s41586-026-10326-9"
    t.producing_step = "crossref"
    t.upgrades_available = upgrades or []
    with t.time_step("crossref") as h:
        h.outcome = "hit"
    return t


def test_no_footer_when_diag_disabled(monkeypatch):
    # Simulate diagnostic_output: false
    import src.formatters.slack_formatter as sf
    monkeypatch.setattr(sf, 'get_config', lambda: {'diagnostic_output': False}, raising=False)
    import src.utils.config_loader as cl
    monkeypatch.setattr(cl, 'get_config', lambda: {'diagnostic_output': False})
    blocks = format_as_blocks(_fake_meta(), trace=_fake_trace())
    assert not any(b.get('type') == 'context' for b in blocks)


def test_footer_present_when_diag_enabled(monkeypatch):
    import src.utils.config_loader as cl
    monkeypatch.setattr(cl, 'get_config', lambda: {'diagnostic_output': True})
    blocks = format_as_blocks(_fake_meta(), trace=_fake_trace())
    contexts = [b for b in blocks if b.get('type') == 'context']
    assert len(contexts) == 1
    text = contexts[0]['elements'][0]['text']
    assert '10.1038/s41586-026-10326-9' in text
    assert 'crossref' in text


def test_upgrade_nudges_shown_in_footer(monkeypatch):
    import src.utils.config_loader as cl
    monkeypatch.setattr(cl, 'get_config', lambda: {'diagnostic_output': True})
    ups = [UpgradeAvailable(
        package='crawl4ai', installed_version='0.7.4', latest_version='0.9.0',
        upgrade_cmd="uv pip install -U 'crawl4ai>=0.9.0'", source='PyPI')]
    blocks = format_as_blocks(_fake_meta(), trace=_fake_trace(upgrades=ups))
    ctx = [b for b in blocks if b.get('type') == 'context'][0]
    # Second element carries the upgrade nudge
    bodies = ' '.join(el['text'] for el in ctx['elements'])
    assert 'crawl4ai' in bodies and '0.9.0' in bodies


def test_no_trace_means_no_footer(monkeypatch):
    import src.utils.config_loader as cl
    monkeypatch.setattr(cl, 'get_config', lambda: {'diagnostic_output': True})
    blocks = format_as_blocks(_fake_meta(), trace=None)
    assert not any(b.get('type') == 'context' for b in blocks)
