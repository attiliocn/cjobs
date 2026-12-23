# cjobs Architecture & Design Decisions

This document records the canonical CLI grammar, runtime contracts, and engineering conventions for `cjobs`. End-user installation and usage live in [`README.md`](../README.md); agent operational rules live in [`AGENTS.md`](../AGENTS.md).

## 1. CLI Grammar & UX Principles

Standard command grammar (adopted from `v0.19.0+`):

```text
cj <menu>                  -> show help (no_args_is_help=True)
cj <menu> <action>         -> execute action
cj <menu> <action> --<mod> -> modify how the action runs
```

- **Verbs for actions, nouns for groups:** actions (`list`, `info`, `add`, `remove`, `sync`, `start`, `check`, `get`) live under noun/topic groups (`gen`, `software`, `sources`, `modules`, `sample`, `probe`, `init`, `profiles`, `doctor`, `update`).
- **Maximum depth of 2 levels:** every command fits `cj <menu> <action> [--<mod>]`. Do not hide sub-entities as reserved positional arguments inside `list` (e.g., `sources` and `modules` are top-level groups in `Environment`).
- **One action, one path:** do not duplicate subcommands and flags (e.g., `cj update` vs `--update`, `cj version` vs `--version`, `cj gen --submit` vs `cj submit`). Flags only modify *how* an action runs.
- **Atomic read-only exception:** `cj version` runs directly without a subcommand because it only prints the version string.
- **Current / finalized menu alignment:**
  - `cj gen` -> help | `cj gen {orca, gaussian, xtb, crest, gxtb}` (each shows help when invoked bare)
  - `cj software` -> help | `list [--software]`, `info <target>`, `add <alias> <software> <path>`, `remove <alias> [--yes/-y]`
  - `cj sources` -> help | `list`, `add <name> <path> [--remote] [--readonly]`, `remove <name> [--yes/-y]`, `sync [--source] [--dry-run]`
  - `cj modules` -> help | `list [filter]`
  - `cj sample` -> help | `list`, `get <name> [--dir/-d, --force/-f, --all]`, `suite [--dir/-d, --force/-f]`
  - `cj probe` -> help | `start [--no-compute, -P/--partition, ...]`
  - `cj init` -> help | `start [--profile/-p, --from-probe, --config]` (always interactive; `--non-interactive` removed)
  - `cj profiles` -> help | `path`, `show`, `use <name>`, `nuke [--yes/-y]`
  - `cj doctor` -> help | `start [--profile/-p, --check-remote, --config]`
  - `cj update` -> help | `check [--ref]`, `start [--ref]`
- **Help is part of the UX:** command panels render before option panels, ordered by priority (`Execution`, `Environment`, `Configuration`, `ADDINS`). Commands that require arguments or group actions use `no_args_is_help=True`.
- **Honest detection & actionable errors:** never invent fallback defaults when `sbatch`, `qsub`, or container runtimes are missing; return `None` / explicit errors naming the next step (e.g., `Valid IDs:` when `--artifact` is omitted).
- **Non-blocking CLI:** network, sync, and scheduler waits must stream progress to `stderr`, enforce a configurable timeout, and cancel cleanly on `Ctrl+C`.
- **Destructive commands:** confirm by default (safe answer = No), provide `--yes/-y`, and remain idempotent (e.g., `cj profiles nuke`).
- **Language:** codebase, CLI help, errors, docs, and commits are in English (`en-US`).

## 2. `cj gen` Contract

- **Software subcommands:** `cj gen {orca, gaussian, xtb, crest, gxtb}` isolate software-specific options so each subcommand's `--help` only shows applicable flags:
  - `orca`: `--mem-surplus`, `--xtb-version` (panel `ORCA`; `--xtb-version` exports `ORCA_XTB_VERSION`).
  - `gaussian`: shared panels only.
  - `xtb`: `--flags/-f`, `--xtb-version`, `--use-input` (panel `xTB`; `--xtb-version` exports `XTB_VERSION`).
  - `crest`: `--flags/-f`, `--xtb-version`, `--crest-version`, `--standalone`, `--use-input`, `--use-reference` (panel `CREST`; versions export `XTB_VERSION` / `CREST_VERSION`).
  - `gxtb`: `--flags/-f` (panel `g-xTB`).
- **Shared option panel order:** `Job`, `Resources`, `Scheduler Options`, `Supporting files`, `Environment`, `Configuration`.
- **Runtime environment:** `--env KEY=VALUE` (repeatable, shared `Environment` panel) exports variables in the job script. Explicit `--xtb-version` / `--crest-version` values are validated against the artifact's `.meta.toml` `[[tools]]` versions when the sidecar lists them.
- **xTB/CREST adjustments:** `OMP_STACKSIZE` respects an external override (`${OMP_STACKSIZE:-4G}`), `OMP_MAX_ACTIVE_LEVELS=1`, `crest` gets `-T <num_threads>` automatically (unless `-T`/`--threads` is in `--flags`), `xtb` with `--use-input` appends `--input xtb.inp` (unless already in `--flags`), and `crest` with `--use-input` appends `--cinp crest.inp` (unless already in `--flags`).
- **Standard staged filenames:** `--use-input` stages `<basename>.inp` as `xtb.inp`/`crest.inp` and `--use-reference` stages `<basename>.ref` as `coord.ref`; the program-default target names allow the same input/reference to be shared across N geometries.
- **Submission:** `cj gen <software> --submit` replaces the removed `cj submit` command (no legacy alias, no short flag).
- **Automatic mode default:** `--mode` defaults to `single` for 1 input and `array` for 2+ inputs; explicit `--mode` always wins.
- **Treated options vs raw scheduler pass-through:**
  - Treated options (`--name`, `--cores`, `--mem-gb`, `--time`, `--partition`, `--mode array`) are translated by each backend/template into native `#SBATCH` or `#PBS` directives.
  - `--scheduler-options` (repeatable) passes raw directives straight into `#SBATCH <value>` / `#PBS <value>` with **no translation**, no flag registry, and no reserved-directive blocklist in the current version (reserved-directive blocking is deferred as a future option).
  - Integrity validation only: strip whitespace, reject empty strings, reject `\n`/`\r`/`\x00`, reject redundant `#SBATCH`/`#PBS` prefixes, and require a leading `-`.
- **Supporting files:** `--send-files` and `--send-dir` (repeatable) stage 1 or more files/directories into `$jobDir`.

## 3. Output Naming & Collision Guards

- **Control files (`cj gen`):** retain the `cjobs_` prefix so users can run `rm cjobs_*` without touching inputs or results:
  - `single` (1 input): `cjobs_<stem>.sh`
  - `array` / `sequential` (default): `cjobs_<mode>-<software>.sh` and `cjobs_<mode>-<software>.csv` (or `cjobs_<name>.*` with `--name`).
  - Re-running `cj gen` before submission is allowed and prints a warning when overwriting existing `cjobs_*` files.
- **Execution outputs (no `job_id` by default for clean autocomplete):**
  - Success archive: `<basename>.tar.gz`
  - Failure archive: `<basename>_failed.tar.gz`
  - Slurm `stdout`: `<basename>.stdout` (`single`/`array`), `<job_name>.stdout` (`sequential`).
  - PBS Pro: `<job_name>.stdout` and `<job_name>.stderr`.
- **Defense-in-depth collision policy (no `.lock` files on NFS):**
  1. `cj gen` fails fast if `<basename>.tar.gz`, `<basename>_failed.tar.gz`, or `<basename>.stdout` already exists for any selected input.
  2. `run_single_input()` in Bash checks for existing `<basename>.tar.gz` / `<basename>_failed.tar.gz` before launching the calculation.
  3. On race conditions at completion, `archive_current_job()` and Slurm `stdout` renaming fall back to `_<job_id>` so existing outputs are never overwritten.

## 4. `cj update` Contract

- **Version check:** queries the GitHub Contents API (`api.github.com/repos/attiliocn/cjobs/contents/src/cjobs/__init__.py?ref=<ref>`) with `Accept: application/vnd.github.raw`, `User-Agent: cjobs/<version>`, and `Cache-Control: no-cache` to bypass the 5-minute `raw.githubusercontent.com` CDN cache.
- When running from a `uv tool install` environment, `perform_update()` builds:
  ```text
  uv tool install --reinstall --force --python <major.minor> <spec>
  ```
- It flushes `stdout`/`stderr` and calls `os.execv(uv_bin, cmd)` to replace the Python process, preventing open file handles inside `~/.local/share/uv/tools/cjobs/lib` from triggering `os error 39 (Directory not empty)` on NFS.

## 5. `cj probe` Contract

- Always writes **both** `.md` and `.json` outputs paired with date and short hash:
  - `cjobs_probe_<host>_<YYYYMMDD>_<hash>.md`
  - `cjobs_probe_<host>_<YYYYMMDD>_<hash>.json`
- Focus is deterministic cluster discovery to configure `cjobs` (no LLM/agent runs inside the cluster); the Markdown report may double as a factual base for a site `AGENTS.md` created offline.
- Probes all detected Slurm/PBS partitions by default (`-P` repeatable); skips Slurm partitions reporting `0` idle CPUs via `sinfo -h -p <part> -o '%T|%C'` with a warning.
- Requests `--gres=gpu:1` on Slurm partitions whose `GRES` contains `gpu` and runs `nvidia-smi` (stripping ANSI codes from `container_version`/`container_error`/`gpus`/`gpu_error`).
- Revalidates NFS directory entry caches (`os.listdir` + up to 10 s retry) before declaring a missing `OUT_FILE`, and appends `.stdout`/`.stderr` tails plus `sacct` summary on failure.
- Compute sentinel collects hardware/scratch/container info plus NSS/SSSD identity checks, writability of `$HOME`/`$SLURM_SUBMIT_DIR`/`$SCRATCH_BASE`, and captures container `--version` `stderr` on failure.

## 6. Software Runtime Recipes

- All three execution modes (`single`, `array`, `sequential`) share a single `run_single_input()` Bash function in `src/cjobs/generator/templates/job.sh.j2`.
- Container recipes support `exec` (preferred for modern containers with `%environment` and wrappers such as `/usr/local/bin/orca`) and `run` (legacy `%runscript`).
- Slurm headers distinguish MPI (`--ntasks=N` for ORCA) from OpenMP (`--ntasks=1` + `--cpus-per-task=N` for Gaussian, xTB, CREST, g-xTB).
- `xtb`, `gxtb`, and `crest` merge stderr into their output file (`> <tool>.output 2>&1 &`, matching `main`) so normal-termination markers emitted on stderr are preserved in the primary output; `orca` and `gaussian` keep `2> stderr.log`.

## 7. `cj sample suite` Contract

- **Command:** `cj sample suite [--dir/-d PATH] [--force/-f]` (2-level action alongside `list` and `get`; no `--software` filter — always delivers the full suite).
- **Default folder:** `./cj_smoke-tests/`.
- **Planned tree (currently delivered as an empty placeholder folder until artifacts are supplied):**
  - `array/` and `sequential/` (root): lightweight xTB tests (smaller container) for `--mode array` and `--mode sequential`, kept outside `xtb/`, `orca/`, and `gaussian/`.
  - `orca/` and `gaussian/`: `01_sp`, `02_opt`, `03_nbo`, `04_optts`, `05_optts_readhess`, plus `irc` *(future)*.
  - `xtb/`: `01_opt_xyz`, `02_opt_input` (`--use-input`).
  - `crest/`: `01_confsearch`, `02_confsearch_input` (`--use-input`), `03_qcg` (also checks for `xtbiff`).
  - `gxtb/`: `01_sp`, `02_opt`.
- **Content & verification:** each folder carries a `README.md` with suggested `cj gen ...` command(s), expected results for **manual** user verification (no `cj sample check`), and the `cjobs` version of its last update (`Last updated for cjobs vX.Y.Z`). Raw reference outputs are deferred until suite sizes are evaluated.
- **Deferred (future):** `irc` (ORCA/Gaussian), an intentional failure test (`_failed.tar.gz`), and an optional runner script.

## 8. Development & Technical Debt

- **Local dev helper:** `scripts/dev-env.sh` (`bash`/`zsh`, direct `source` only — no symlink mode). Always resets `CJOBS_DEV_DIR` to `$PWD` and `CJOBS_CONFIG` to `$PWD/config.toml` on each `source`.
- **Versioning & commits:** SemVer `2.0.0` + Conventional Commits (`!` and `BREAKING CHANGE:` for renames/removals).
- **Verification:** `uv run ruff check src tests` and `uv run pytest` (plus `shellcheck` on rendered job scripts).
- **Typer internals (`src/cjobs/cli_help.py` & `ADDINS`):** tracked in `README.md` under *Technical Debt / Review Notes* and guarded by `tests/test_cli_menu.py`. Re-check on every Typer upgrade.
