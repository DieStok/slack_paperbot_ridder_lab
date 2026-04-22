"""Submit/reuse an Ollama GPU job on the HPC cluster.

Usage:
    runner = OllamaRunner(cfg)
    url = runner.ensure_available(timeout_s=600)   # returns http://node:11434
    client = OllamaClient(host=url, model=cfg['model'], num_ctx=cfg['context_length'])

Design:
- `start_ollama.sh` at the configured scripts dir auto-shuts the server down
  after 40 minutes idle. We just need to (a) check whether a server is
  reachable, (b) if not, submit a fresh sbatch that starts it + pulls the
  model + publishes its URL to a state file, then (c) wait for readiness.
- Multiple bot runs within the 40-minute idle window reuse the same GPU job.
"""

from __future__ import annotations

import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, Optional

import requests

from ..utils.logger import get_logger


_DEFAULT_READY_TIMEOUT_S = 600


def _resolve_to_project(value: str, project_root: Path) -> Path:
    p = Path(value)
    if p.is_absolute():
        return p
    return (project_root / p).resolve()


class OllamaRunner:
    def __init__(
        self,
        cfg: Dict[str, Any],
        *,
        project_root: Path,
        browsers_path_cfg: Optional[str] = None,
    ):
        """`cfg` is the `fallback.llm` block from config.yaml.

        `browsers_path_cfg` is the `fallback.crawl4ai.playwright_browsers_path`
        value — passed separately because this runner is under `fallback.llm`
        but the sbatch script wants to export PLAYWRIGHT_BROWSERS_PATH so that
        any crawl4ai task we later launch from inside the same SLURM job uses
        the same binaries. Relative paths resolve against the project root.
        """
        self._cfg = cfg
        self._project_root = project_root
        self._endpoint_cfg = cfg.get('ollama_endpoint')  # may be None → auto-discover
        self._state_file = project_root / cfg.get('endpoint_state_file', 'data/ollama_endpoint.txt')
        # Env var wins over the config value so the committed placeholder
        # (`/path/to/your/ollama/install`) can be overridden locally
        # without touching the tracked config file. Populate
        # OLLAMA_SCRIPTS_DIR in config/.env.
        import os as _os
        self._scripts_dir = Path(
            _os.getenv('OLLAMA_SCRIPTS_DIR') or cfg['ollama_scripts_dir']
        )
        self._model = cfg['model']
        self._num_ctx = int(cfg.get('context_length', 128000))
        self._kv_cache_type = cfg.get('kv_cache_type', 'q8_0')
        self._sbatch = cfg.get('sbatch') or {}
        if browsers_path_cfg:
            self._browsers_path = _resolve_to_project(browsers_path_cfg, project_root)
        else:
            self._browsers_path = project_root / 'browsers'
        self._log = get_logger()

    def endpoint(self) -> Optional[str]:
        """Return the best-known endpoint URL (may be unreachable)."""
        if self._endpoint_cfg:
            return self._endpoint_cfg
        if self._state_file.exists():
            try:
                url = self._state_file.read_text().strip()
                return url or None
            except OSError:
                return None
        return None

    def gpu_info(self) -> Optional[str]:
        """Return the one-line GPU description written by the sbatch script.

        Example: `Tesla V100-PCIE-16GB, 16384 MiB` -> `Tesla V100-PCIE-16GB (16 GB)`.
        """
        gpu_file = self._project_root / 'data' / 'ollama_gpu.txt'
        if not gpu_file.exists():
            return None
        try:
            raw = gpu_file.read_text().strip()
        except OSError:
            return None
        if not raw or 'unavailable' in raw.lower():
            return None
        # First line only (we care about GPU 0 when multi-GPU is unusual for this bot).
        first = raw.splitlines()[0]
        parts = [p.strip() for p in first.split(',')]
        if len(parts) == 2 and parts[1].endswith('MiB'):
            mib = int(parts[1].split()[0])
            return f"{parts[0]} ({mib // 1024} GB)"
        return first

    def gpu_memory_stats(self) -> Optional[dict]:
        """Return median/mean/max GPU memory-used from the profiling log.

        None if the log doesn't exist or has no data points yet.
        """
        mem_file = self._project_root / 'data' / 'ollama_memory_log.csv'
        if not mem_file.exists():
            return None
        try:
            lines = mem_file.read_text().splitlines()
        except OSError:
            return None
        # Skip header
        values = []
        for line in lines[1:]:
            parts = line.split(',')
            if len(parts) < 3:
                continue
            try:
                values.append(float(parts[2]))   # memory_used_mib
            except ValueError:
                continue
        if not values:
            return None
        values.sort()
        n = len(values)
        median = values[n // 2] if n % 2 else (values[n // 2 - 1] + values[n // 2]) / 2
        return {
            'samples': n,
            'median_mib': median,
            'mean_mib': sum(values) / n,
            'max_mib': max(values),
        }

    def ping(self, url: str, timeout_s: float = 3) -> bool:
        try:
            r = requests.get(f"{url.rstrip('/')}/api/tags", timeout=timeout_s)
            return r.ok
        except requests.RequestException:
            return False

    def ensure_available(self, timeout_s: int = _DEFAULT_READY_TIMEOUT_S) -> str:
        """Return a reachable endpoint URL. Submits sbatch if needed.

        On submission, also pulls the configured model (may be slow on cold
        GPU — ~30 GB for batiai/qwen3.6-35b:q6). Later bot runs within the
        40-min idle window reuse the existing server.
        """
        cached = self.endpoint()
        if cached and self.ping(cached):
            self._log.info(f'[ollama-runner] reusing endpoint {cached}')
            return cached

        self._log.info('[ollama-runner] no live endpoint; submitting sbatch')
        jobid = self._submit_sbatch()
        deadline = time.time() + timeout_s
        poll_s = 5
        while time.time() < deadline:
            # sacuct / squeue check: fail-fast if the job dies
            if self._job_is_dead(jobid):
                raise RuntimeError(f'Ollama sbatch {jobid} terminated before readiness')
            url = self.endpoint()
            if url and self.ping(url):
                self._log.info(f'[ollama-runner] endpoint ready at {url} (after ~{int(time.time() - (deadline - timeout_s))}s)')
                return url
            time.sleep(poll_s)
            poll_s = min(poll_s + 2, 20)

        raise TimeoutError(f'Ollama endpoint not reachable within {timeout_s}s')

    # ------------------------------------------------------------------ #
    # Internals
    # ------------------------------------------------------------------ #

    def _submit_sbatch(self) -> str:
        """Write a per-run sbatch script and submit it; return jobid."""
        script_path = Path(tempfile.mkdtemp(prefix='paperbot_ollama_')) / 'start.sbatch'
        script_path.write_text(self._sbatch_script())

        cmd = ['sbatch', '--parsable', str(script_path)]
        self._log.info(f'[ollama-runner] $ {" ".join(cmd)}')
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        if result.returncode != 0:
            raise RuntimeError(
                f'sbatch failed: rc={result.returncode}  stderr={result.stderr.strip()}'
            )
        jobid = result.stdout.strip().split(';')[0]
        self._log.info(f'[ollama-runner] submitted jobid={jobid}')
        return jobid

    def _job_is_dead(self, jobid: str) -> bool:
        try:
            r = subprocess.run(
                ['sacct', '-j', jobid, '--format=State', '--noheader', '--parsable2'],
                capture_output=True, text=True, timeout=10,
            )
            if r.returncode != 0:
                return False
            states = {s.strip().upper() for s in r.stdout.splitlines() if s.strip()}
            dead = {'FAILED', 'CANCELLED', 'TIMEOUT', 'NODE_FAIL', 'BOOT_FAIL', 'OUT_OF_MEMORY'}
            return bool(states & dead)
        except Exception:                     # noqa: BLE001
            return False

    def _sbatch_script(self) -> str:
        """Compose the sbatch body for `start_ollama.sh`.

        GPU-request precedence (SLURM rejects mixing typed `--gres=gpu:<sku>:N`
        with untyped `--gpus-per-node=N`):

          1. If `sbatch.gres` is set  → emit only `#SBATCH --gres=<...>`
          2. Else                     → emit only `#SBATCH --gpus-per-node=<N>`

        Inspect available GPU types with `sinfo -o "%G %P %N"`.
        """
        s = self._sbatch
        state_file = self._state_file.resolve()
        gres = (s.get('gres') or '').strip()
        constraint = (s.get('constraint') or '').strip()
        if gres:
            gpu_line = f"#SBATCH --gres={gres}"
        else:
            gpu_line = f"#SBATCH --gpus-per-node={s.get('gpus_per_node', 1)}"
        constraint_line = f"#SBATCH --constraint={constraint}" if constraint else ""
        return f"""#!/bin/bash
#SBATCH --job-name=paperbot_ollama
#SBATCH --account={s.get('account', 'compgen')}
#SBATCH --partition={s.get('partition', 'gpu')}
{gpu_line}
{constraint_line}
#SBATCH --cpus-per-task={s.get('cpus_per_task', 8)}
#SBATCH --mem={s.get('mem', '128G')}
#SBATCH --time={s.get('time', '04:00:00')}
#SBATCH --output={self._project_root.resolve()}/logs/ollama_%j.out
#SBATCH --error={self._project_root.resolve()}/logs/ollama_%j.err

set -eo pipefail

cd {self._scripts_dir}

# --- GPU info snapshot (once) ---
# Captures SKU + total VRAM so the bot can attach it to diagnostics footers.
nvidia-smi --query-gpu=name,memory.total --format=csv,noheader \\
  > {self._project_root.resolve()}/data/ollama_gpu.txt 2>/dev/null || echo 'nvidia-smi unavailable' > {self._project_root.resolve()}/data/ollama_gpu.txt

# --- Memory profiling (every 150 s = 2.5 min) in the background ---
# Column format: epoch,gpu_index,memory_used_mib,memory_free_mib,utilization_gpu_pct
{{
  echo "epoch,gpu_index,memory_used_mib,memory_free_mib,utilization_gpu_pct" > {self._project_root.resolve()}/data/ollama_memory_log.csv
  while true; do
    ts=$(date +%s)
    nvidia-smi --query-gpu=index,memory.used,memory.free,utilization.gpu \\
               --format=csv,noheader,nounits 2>/dev/null | \\
      awk -v t="$ts" -F', ' '{{print t","$1","$2","$3","$4}}' \\
      >> {self._project_root.resolve()}/data/ollama_memory_log.csv
    sleep 150
  done
}} &
MEM_MONITOR_PID=$!
trap "kill $MEM_MONITOR_PID 2>/dev/null || true" EXIT

# KV-cache quantization halves VRAM footprint at 128k context (Unsloth: lossless).
export OLLAMA_KV_CACHE_TYPE={self._kv_cache_type}
# Context length — agent/web workloads per docs.ollama.com should use >=64k.
export OLLAMA_CONTEXT_LENGTH={self._num_ctx}
# Repo-local Playwright browsers — keeps the bot self-contained. Install
# once with: PLAYWRIGHT_BROWSERS_PATH=<repo>/browsers uv run playwright install chromium --only-shell
export PLAYWRIGHT_BROWSERS_PATH={self._browsers_path}

./start_ollama.sh

# Publish endpoint URL for the paper-bot (hostname must be short form so the
# submit node can resolve it on the cluster's private network).
NODE=$(hostname -s)
ENDPOINT="http://${{NODE}}:11434"
mkdir -p "$(dirname {state_file})"
echo "$ENDPOINT" > {state_file}

# Pull the model (no-op if already cached). Takes real wall-time the first
# time (tens of GB). Subsequent runs are instant.
./bin/ollama pull {self._model}

# Warmup request to force model load into GPU so `ollama ps` shows it.
curl -fsS -X POST "$ENDPOINT/api/generate" \\
     -H "Content-Type: application/json" \\
     -d '{{"model":"{self._model}","prompt":"hi","stream":false,"options":{{"num_ctx":{self._num_ctx},"num_predict":1}}}}' \\
     > /dev/null

# Post-load guard: warn (don't fail) if model isn't 100% GPU.
# The `ollama ps` context column is followed by a human-readable "UNTIL"
# field ("4 minutes from now"), so column-indexing is fragile; we match
# on PROCESSOR=100% GPU as the sanity check and rely on the server-side
# OLLAMA_CONTEXT_LENGTH env var for context enforcement.
if ! ./bin/ollama ps | grep -q "100% GPU"; then
  echo "WARN: ollama ps does not report 100% GPU; model may be on CPU."
  echo "      Raise VRAM (sbatch.gres) or reduce context_length."
  # Do NOT exit 1 — sbatch continues so the server remains reachable; the bot
  # will flag slow responses through ChainTrace timings + error messages.
fi
./bin/ollama ps

# Block for the remaining sbatch time budget; start_ollama.sh's monitor will
# shut the server down after 40 min idle.
wait
"""
