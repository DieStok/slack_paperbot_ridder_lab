---
title: Eliminate hardcoded Ollama scripts path in upgrades/version_check.py
date: 2026-04-26
type: brainstorm
status: open
---

# Eliminate hardcoded Ollama scripts path in upgrades/version_check.py

## What We're Building

A single-line correctness fix that completes the bot's portability story.

`src/upgrades/version_check.py:36` currently embeds a hardcoded HPC path inside a string that's surfaced to humans when an Ollama-server upgrade is available:

```python
'ollama-server': ('ollama/ollama',
                  "cd /hpc/compgen/projects/ollama/ollama_run/analysis/dstoker && "
                  "./ollama_installer_for_deridder_hpc_folder.sh --version {latest}"),
```

This is the **last hardcoded `/hpc/compgen/...` path in the bot's source code.** Every other absolute path in the bot has been either env-var-driven (`OLLAMA_SCRIPTS_DIR`, `PROJECT_ROOT`-relative) or scoped to docs only.

The fix: read `OLLAMA_SCRIPTS_DIR` from env (already a documented env var in `config/.env`), fall back to a neutral placeholder string when unset.

## Why This Approach

**Match the existing convention, don't invent a new one.** The bot already reads `OLLAMA_SCRIPTS_DIR` from env in `src/llm/ollama_runner.py:62` and `config/config.yaml:202`. The upgrade hint string is the only place that ignores it.

**Narrow scope.** The plan that moved the bot into the monorepo (`/hpc/compgen/projects/lab_ai_automation/docs/plans/2026-04-26-feat-lab-ai-monorepo-init-plan.md`) flagged this as the only functional refactor needed for portability. Other "portability" work — aligning with the lab_ai_automation conventions (`LAB_AI_DATA_DIR`, `LAB_AI_LOG_DIR`, etc.) — is a separate, larger conversation deferred to a future brainstorm.

**Backwards-compatible.** A reader who runs the bot from any path with `OLLAMA_SCRIPTS_DIR` set sees an upgrade hint that points at their actual install. A reader without the env var set sees a generic placeholder rather than a misleading specific path. Nobody is worse off.

## Key Decisions

| Decision | Choice | Rationale |
|---|---|---|
| Where does the Ollama scripts dir come from in this string? | `os.getenv('OLLAMA_SCRIPTS_DIR')` at call time | Matches `ollama_runner.py:62` precedent. |
| Fallback when env var is unset | A neutral placeholder like `<your_ollama_install_dir>` | Don't fabricate a specific path. The hint is informational; users follow the link to GitHub anyway. |
| Resolve at module-load or at call-time? | Call-time | Env vars can be set after import (e.g., via dotenv loaded by the entrypoint). Module-load resolution would freeze early. |
| Test approach | Unit test that asserts the rendered hint string contains the env var's value when set, and a placeholder when unset. | Mirrors existing `tests/unit/` style. No integration test needed — this is a pure-string transformation. |

## Sketch

Approximate change at `src/upgrades/version_check.py` (~36 ± a few lines):

```python
# Before
_GITHUB_REPOS = {
    'ollama-server': ('ollama/ollama',
                      "cd /hpc/compgen/projects/ollama/ollama_run/analysis/dstoker && "
                      "./ollama_installer_for_deridder_hpc_folder.sh --version {latest}"),
    # ... other entries ...
}

# After
def _ollama_install_hint(latest: str) -> str:
    scripts_dir = os.environ.get('OLLAMA_SCRIPTS_DIR', '<your_ollama_install_dir>')
    return (f"cd {scripts_dir} && "
            f"./ollama_installer_for_deridder_hpc_folder.sh --version {latest}")

# Then in the upgrade-printing path, call _ollama_install_hint(latest) instead of
# templating the static string directly.
```

The exact name and call site depend on how `_GITHUB_REPOS` is consumed downstream (a dict-of-tuples lookup elsewhere in the file). The PR author should grep for `'ollama-server'` and adjust.

## Verification After the Refactor

1. `OLLAMA_SCRIPTS_DIR=/some/test/path uv run pytest tests/unit/ -k version_check` — new unit test passes.
2. `OLLAMA_SCRIPTS_DIR=/some/test/path uv run python -c "from src.upgrades.version_check import UpgradeChecker; uc = UpgradeChecker(); ..."` — manual call returns a hint string containing `/some/test/path`.
3. Unset the env var and repeat — the hint contains `<your_ollama_install_dir>`.

## Open Questions

- Should the placeholder be `<your_ollama_install_dir>` (Markdown-style) or `$OLLAMA_SCRIPTS_DIR` (shell-style, encouraging the user to export)? Either works; pick whichever reads more clearly to a tired user staring at a Slack notification.
- Are there OTHER consumers of `_GITHUB_REPOS` that template the path differently? `grep -rn _GITHUB_REPOS src/` — the brainstorm doesn't require searching, but the PR author should before editing.
- Is there appetite to also rename `ollama_installer_for_deridder_hpc_folder.sh`? Out of scope for this brainstorm — that script lives in a different repo and renaming has cross-repo consequences.

## Related but Separate Work (Not in This Brainstorm)

The lab_ai_automation monorepo defines portability conventions (`LAB_AI_DATA_DIR`, `LAB_AI_LOG_DIR`, `OLLAMA_BASE_URL`) that this bot doesn't yet honor. Aligning the bot with those conventions is a larger refactor:

- Replacing project-relative `data/` and `logs/` writes with `LAB_AI_DATA_DIR / 'paper_bot' / ...` paths.
- Honoring `OLLAMA_BASE_URL` directly when set, instead of always going through the `data/ollama_endpoint.txt` discovery dance (which only makes sense on HPC with sbatch-launched Ollama).
- Decoupling the dispatcher pattern from cron+sbatch — adding alternative entry points for systemd timers and laptop dev.

Each of those is a separate brainstorm. **This file is intentionally narrow:** the one-line `version_check.py` fix.

## Next Steps

1. Author opens the file; greps for `_GITHUB_REPOS` and `'ollama-server'`.
2. Adds a small helper function (`_ollama_install_hint` or similar).
3. Adjusts the call site so the hint is computed at call time, not at dict definition.
4. Adds a unit test under `tests/unit/test_version_check.py` (creating the file if needed) covering both env-set and env-unset cases.
5. `uv run pytest tests/unit/test_version_check.py` passes.
6. Commit on `slack_paperbot_ridder_lab.git` `main`. Bump the parent monorepo's submodule pointer in a follow-up commit.

## Origin

This brainstorm was opened in response to the post-execution audit of `docs/plans/2026-04-26-feat-lab-ai-monorepo-init-plan.execution-report.md` (in the parent monorepo at `lab_ai_automation/docs/plans/`), which flagged this as the only remaining hardcoded HPC path in the bot's source after the move to the monorepo on 2026-04-26.
