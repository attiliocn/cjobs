# cjobs (`v0.27.0`)

HPC job generation and workflow suite for scientific computing (Slurm and PBS Pro), designed around cluster-agnostic, offline-safe compute execution.

## Core Design Principles

1. **Software & containers never live in `/scratch`:** containers (`.sif`) and binaries live in persistent `$HOME` storage (optionally synced from cloud remotes via `rclone` on the **login node**).
2. **Uniform, offline-safe compute runtime:** every job stages the software artifact and input into a per-job `$exeDir` in scratch, executes the calculation, archives outputs safely, and deletes `$exeDir` completely (including the staged container/binary).
3. **Fail-safe signal handling and archiving:**
   - Idempotent `clean_job` trap (`EXIT`, `HUP`, `INT`, `TERM`) with graceful child shutdown (`SIGTERM` → 30 s grace → `SIGKILL`).
   - Archives outputs to `<input>.tar.gz` (success) or `<input>_failed.tar.gz` (failure), falling back to `_<jobid>` only on race-condition collision, and stripping large software-specific temporary files (`*.tmp`, `*.bas*`, `*.PAUX.tmp`, `*.densities`, etc.) before compressing failed runs.
   - Verifies GNU `tar` status (`<= 1`); on fatal archive error (`>= 2`), deletes the partial archive and **preserves scratch** for recovery.
   - Validates both process exit code and normal-termination marker (e.g., `ORCA TERMINATED NORMALLY`) before propagating exit status to the scheduler.
4. **Declarative, validated cluster profiles:** `~/.config/cjobs/config.toml` validated via Pydantic v2, capturing scheduler, scratch topology (`shared` vs `node-local`), scratch direct-access model, container runtime (`singularity` / `apptainer` / `none`), and multi-node policy.

## Installation

First, install [`uv`](https://docs.astral.sh/uv/getting-started/installation/) on your machine or HPC login node (no root privileges required).

No repository clone is required on HPC login nodes (installs both `cjobs` and the short alias `cj`):

```bash
# From GitHub (refactor branch)
uv tool install git+https://github.com/attiliocn/cjobs.git@refactor

# Or once published to PyPI
uv tool install cjobs
```

Updating (compares the installed version with the remote repository and reinstalls through `uv`):

```bash
cj update check   # only report whether a newer version exists
cj update start   # install it
```

Manual update with `uv` (without the built-in updater):

```bash
# Reinstall from the repository (forces fetching the latest commit of the branch)
uv tool install --reinstall git+https://github.com/attiliocn/cjobs.git@refactor

# Or, if the repository is private, via SSH
uv tool install --reinstall git+ssh://git@github.com/attiliocn/cjobs.git@refactor

# Once published to PyPI
uv tool upgrade cjobs
```

Uninstalling (or recovering from a broken `uv` tool environment, e.g. after switching Conda/system Python or an interrupted update on NFS):

```bash
uv tool uninstall cjobs

# If the environment is broken (e.g. missing bin/python), remove it directly
rm -rf ~/.local/share/uv/tools/cjobs

# Clean reinstall with a uv-managed Python (outside Conda);
# --force overwrites leftover ~/.local/bin/{cj,cjobs} symlinks
uv tool install --python 3.12 --force git+https://github.com/attiliocn/cjobs.git@refactor
```

For local development:

```bash
uv sync
uv run pytest
uv run ruff check src tests
```

#### Local Dev Helper (`scripts/dev-env.sh`)

Loads an isolated local environment (`bash` or `zsh`) and defines `cjdev` as a shell function pointing to `uv run --project <repo> --quiet cjobs`. It must be loaded with `source` (not executed directly).

From any working/test directory:

```bash
mkdir -p ~/local/cjobs && cd ~/local/cjobs
source /path/to/cjobs/scripts/dev-env.sh
cjdev init start --config "$CJOBS_CONFIG"   # creates ./config.toml on first use
cjdev --help
```

Exported variables (reset on every `source` call):

- `CJOBS_REPO_ROOT`: repository root.
- `CJOBS_DEV_DIR`: current working directory (`$PWD`).
- `CJOBS_CONFIG`: `$CJOBS_DEV_DIR/config.toml`.

Architecture and CLI design contracts are documented in [`docs/architecture.md`](docs/architecture.md).

## CLI Overview

Standard 2-level command layout (`cj <menu> <action> [--<mod>]`). See [`docs/architecture.md`](docs/architecture.md) for design rules.

```text
cjobs (alias: cj)
├── [Execution]
│   └── gen                                                     # generate (and optionally submit) job scripts
│       ├── orca                                                # ORCA job (auto-reads %pal/%maxcore, --mem-surplus)
│       ├── gaussian                                            # Gaussian job
│       ├── xtb                                                 # xTB job (--xtb-version, --flags, --use-input)
│       ├── crest                                               # CREST job (--crest-version, --xtb-version, --standalone)
│       └── gxtb                                                # standalone g-xTB job
├── [Environment]
│   ├── software                                                # manage software artifacts (.sif/binaries) and aliases
│   │   ├── list [--software]                                   # list artifacts (optionally filtered by program)
│   │   ├── info <target>                                       # show full metadata (.meta.toml) for an artifact
│   │   ├── add <alias> <software> <path> [--kind] [--desc]     # register an alias
│   │   └── remove <alias> [--yes/-y]                           # remove an alias from config
│   ├── sources                                                 # manage persistent software/container sources
│   │   ├── list                                                # list sources in priority order
│   │   ├── add <name> <path> [--remote] [--readonly]           # register a source
│   │   ├── remove <name> [--yes/-y]                            # remove a source from config
│   │   └── sync [--source] [--dry-run]                         # sync rclone remotes
│   ├── modules                                                 # inspect cluster environment modules
│   │   └── list [filter]                                       # list available modules (`module avail`)
│   └── sample                                                  # bundled XYZ geometries and smoke-test suite
│       ├── list                                                # list samples, aliases, and license
│       ├── get [name]                                          # copy sample to disk (--all, --dir, --force)
│       └── suite [--dir/-d] [--force/-f]                       # create smoke-test suite folder (cj_smoke-tests/)
└── [Configuration]
    ├── probe                                                   # map cluster structure and health
    │   └── start [...]                                         # run probe (login + all partitions; writes .md and .json)
    ├── init                                                    # create or update a cluster profile
    │   └── start [...]                                         # interactive wizard (accepts --from-probe <json>)
    ├── profiles                                                # inspect and switch profiles in config.toml
    │   ├── path                                                # show config.toml path
    │   ├── show                                                # show configured profiles and active profile
    │   ├── use <name>                                          # set active profile
    │   └── nuke [--yes/-y]                                     # delete config.toml (prompts for confirmation)
    ├── doctor                                                  # validate configuration and login-node environment
    │   └── start [...]                                         # run all checks
    ├── version                                                 # print installed cjobs version
    └── update                                                  # check and install updates via uv
        ├── check [--ref]                                       # check for a newer version without installing
        └── start [--ref]                                       # install update
```

## Quick Start

### 1. Automated Cluster Mapping, Guided Setup & Validation

```bash
# Map cluster structure automatically (login node + compute-node probe by default)
# Writes ./cjobs_probe_<host>.md with a ready-to-use config.toml snippet
cjobs probe start
cjobs probe start --partition normal --save-profile cloudufscar
cjobs probe start --no-compute   # login-node only (skip compute-node job)

# Or run the interactive wizard and validate environment
cjobs init start
cjobs doctor start
cjobs profiles show
```

### 2. Manage Software, Multi-Source Paths & Cluster Modules (Login Node)

```bash
# Add multiple persistent sources (personal $HOME, shared read-only group folder, rclone Drive)
cjobs sources add home ~/software
cjobs sources add group /groups/lab/containers --readonly
cjobs sources add gdrive ~/cjobs-software/gdrive --remote sintcatmol:containers
cjobs sources list
cjobs sources remove group

# Sync configured rclone remote(s) into persistent $HOME cache
cjobs sources sync

# Register aliases and inspect artifacts (with .meta.toml sidecars) + cluster `module avail`
cjobs software add orca611 orca orca-6.1.1.sif --description "ORCA 6.1.1"
cjobs software list
cjobs software list --software orca
cjobs software info orca611
cjobs software remove orca611
cjobs modules list orca
```

### 3. Ready-Made Sample Inputs

Bundled geometries let you build and test a job script in seconds, without
hand-crafting an input file:

```bash
cjobs sample list                 # available samples, aliases, and licenses
cjobs sample get water              # writes water27_h2o.xyz into CWD (3 atoms)
cjobs sample get ts --dir inputs    # BHPERI 13ts_1a transition state (9 atoms)
cjobs sample get melatonin --force  # MCONF_1 melatonin global minimum (33 atoms)
```

| Name | File | Atoms | Use |
|---|---|---|---|
| `water` (aliases `h2o`, `water27`) | `water27_h2o.xyz` | 3 | single point / generation smoke test |
| `ts` (aliases `bhperi`, `transition-state`) | `bhperi_13ts_1a.xyz` | 9 | `optts` / IRC |
| `melatonin` (aliases `mconf`, `conformer`) | `mconf_1_melatonin.xyz` | 33 | `opt` / single point on a medium molecule |

`--all` writes the three files, `--dir/-d` picks the destination, `--force/-f`
overwrites an existing file. Typical flow on a login node:

```bash
mkdir -p smoke && cd smoke
cjobs sample get ts
cjobs gen orca bhperi_13ts_1a.xyz --artifact orca611 --mode single -c 4 -t 1
```

The geometries come from the **GMTKN55** subsets (BHPERI, MCONF, WATER27) and
are redistributed under **CC-BY-4.0**; attribution, references, and the list of
modifications are in [`src/cjobs/samples/data/ATTRIBUTION.md`](src/cjobs/samples/data/ATTRIBUTION.md).

### 4. Generate and Submit Jobs

Supported software recipes: `orca`, `gaussian`, `xtb`, `crest`, `gxtb`.  
Supported schedulers: `slurm`, `pbs-pro`.  
Supported modes: `single`, `array`, `sequential`.

```bash
# ORCA array job: auto-discovers *.inp in natural order, reads %pal/%maxcore,
# and sizes --mem with 100% surplus (2x nprocs * %maxcore)
cjobs gen orca --artifact orca611 --mode array --name dlpno_batch

# Generate and submit directly (respecting --partition / profile defaults)
cjobs gen orca --artifact orca611 --mode array --name dlpno_batch --partition normal --submit

# Pass raw scheduler directives and stage extra directories
cjobs gen orca --artifact orca611 --scheduler-options "--account=chem" --send-dir params

# Validate without writing files or submitting
cjobs gen orca --artifact orca611 --dry-run

# Gaussian, xTB, CREST, g-xtb examples
cjobs gen gaussian mol.gjf --artifact g16 -c 8 -m 32 -t 48 --mode single
cjobs gen xtb mol.xyz --artifact xtb65 -c 4 -m 8 -t 4 -f "--gfn 2 --opt" --use-input --xtb-version 6.5.1
cjobs gen crest mol.xyz --artifact crest212 -c 8 -m 16 -t 24 -f "--gfn2 --ewin 6" --use-reference
cjobs gen crest mol.xyz --artifact xtbcrest -c 8 -m 16 -t 24 --crest-version 3.0.2 --xtb-version 6.8.0 --env OMP_STACKSIZE=2G
cjobs gen gxtb mol.xyz --artifact xtbcrest -c 4 -m 8 -t 4
```

## Repository Layout

```text
pyproject.toml
README.md
AGENTS.md
src/cjobs/
  cli.py                 # Typer CLI (init, doctor, probe, profiles, software, sample, gen)
  config/                # Pydantic models, TOML store, init wizard, doctor checks
  probe/                 # Automated login-node & compute-node cluster probing
  software/              # Login-node artifact manager/rclone sync + software recipes
  samples/               # Bundled GMTKN55 geometries (water, TS, melatonin) for smoke tests
  parsers/               # ORCA resource parser (%pal, %maxcore) & natural sorting
  schedulers/            # Slurm and PBS Pro backends
  generator/             # JobSpec validation, builder, and Jinja2 templates
tests/
  test_config.py         # Schema & doctor tests
  test_probe.py          # Cluster probe parsing, compute script, and profile inference tests
  test_orca_parser.py    # ORCA input parsing & natural sort tests
  test_software.py       # Artifact registry & /scratch guard tests
  test_samples.py        # Bundled sample XYZ integrity & `cj sample` CLI tests
  test_generator.py      # Jinja2 rendering, bash -n / shellcheck, CLI tests
  test_runtime_bash.py   # Local Bash runtime simulation (success, failure, SIGTERM trap, tar failure, sequential)
```

## Roadmap (Future — `v0.5.0+`)

Tracked features and user-feedback items to implement next:

- **F1. Local Slurm Mini-Cluster in Docker/Podman (Level-3 E2E tests):** `docker-compose` with 1 controller + 2 compute nodes reproducing `shared` vs `node-local` scratch topologies for real `sbatch`/`squeue`/`sacct`/multi-node testing.
- **F2. Advanced Multi-Node Support:** distributed staging/cleanup (`sbcast`/`srun`) and hybrid MPI + container execution across multiple nodes (e.g., multi-node ORCA).
- **F3. Queue Operations & Visibility:** `cjobs status` (`squeue`/`sacct`/`qstat` summary and cluster resource visibility), `cjobs cancel`, and `cjobs logs`.
- **F4. Native Queue Throttling:** evolve legacy `queue_slurm.sh`/`queue_pbs.sh` into controlled batch submission respecting cluster queue-slot limits.
- **F5. Post-Processing & Collection:** `cjobs collect` for selective extraction (keeping archives compressed by default on user storage), convergence/status summaries, and optional `rclone` output upload.
- **F6. Interactive Access & Isolated Scratch Inspection:** `cjobs shell` / `cjobs inspect` via `srun` / `qsub -I` for clusters with `scratch.direct_access = false`.
- **F7. Extensibility:** user-defined software recipes and custom Jinja2 templates under `~/.config/cjobs/`, additional schedulers (SGE/LSF), and configurable archive compression (`.tar.zst`).
- **F8. Mixed-Config Multiple Jobfiles in One Directory:** explicitly verify and test running heterogeneous jobfiles from the same folder (e.g., one conformer in `--mode single` at 40 cores + remaining conformers in `--mode array` at 8 cores) without CSV or output collisions.
- **F9. Array Slice Selection & Concurrency Limit:** CLI support for array index ranges/slices (e.g., `1-3`, `2-5` for quick test runs before launching the full batch) and native concurrency step limits (`%5`, `%10`).
- **F10. Scheduler Directive Pass-Through & Opt-In `--time=max`:** allow passing arbitrary `#SBATCH`/`#PBS` directives via CLI (evaluating validation policy) and evaluate an explicit opt-in `--time=max` flag (never as default).
- **F11. Dedicated IRC Workflow (ORCA & Gaussian):** dedicated subcommand (e.g., `cjobs orca irc` + Gaussian equivalent) accepting TS geometry + optional Hessian file, supporting `Direction both` or split `forward`/`backward` jobs, `InitHess read` / `Hess_Filename`, and automatic Hessian staging (`${job%_*}.hess`).
- **F12. Cross-Runtime Timeout / Failure File-Return Audit:** extend automated `SIGTERM`/walltime file-return tests beyond ORCA to Gaussian, xTB, and CREST, and verify against real clusters.

### Technical Debt / Review Notes

- **CLI help panel ordering (`src/cjobs/cli_help.py`):** Typer has no public hook for
  panel order (`rich_format_help` hard-codes Options before Commands). The module ports
  that renderer and depends on Typer internal helpers (`typer.rich_utils._print_commands_panel`,
  `_print_options_panel`, `_get_help_text`, `_get_rich_console`, `_fix_linebreaks`,
  `_make_rich_text`, `_RICH_HELP_PANEL_NAME`, `highlighter`; `typer.core.HAS_RICH`,
  `MARKUP_MODE_KEY`). Written against Typer 0.29.4. Re-check on
  every Typer upgrade and run `tests/test_cli_menu.py`; replace with the public API if
  Typer ever exposes a panel-order hook.
- **`ADDINS` completion switches (`src/cjobs/cli.py` `main`):** the built-in Typer
  `--install-completion`/`--show-completion` options cannot be assigned a
  `rich_help_panel`, so the app sets `add_completion=False` and re-declares both options
  with callbacks from `typer.completion`. Revisit when Typer supports panels for them.

### Under Evaluation (Not Committed Yet)

- **Completion Notifications (Telegram / WhatsApp):** automated calculation summary on completion (optimization status/plot, imaginary frequencies, Gibbs correction, single-point energy, CREST conformer count; ORCA/Gaussian/CREST/xTB).
- **Active Monitoring & Auto-Resubmission After Timeout:** evaluate feasibility vs. structural risk and user control.
- **Multi-Queue Allocation ("Rush Mode"):** coordinated multi-jobfile generation across idle nodes in different partitions.

### Release Notes / Credits

- Include an explicit thank-you in release notes to **Ariel Araújo**, **Rafaela Binda**, and **Mateus Costa** for their feedback and requirements.
