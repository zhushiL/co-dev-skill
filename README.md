# co-dev-skill

An Agent Skill for tightly-coupled collaborative development across **Antigravity CLI (`agy`)** and **Codex CLI (`codex`)**.

## Workflow

| Stage | CLI | Model & Reasoning | Mode | Role |
| :--- | :--- | :--- | :--- | :--- |
| **1. Plan** | `agy` | `gemini-4-neon-high` | `--mode plan --sandbox` (read-only) | Reads requirements & codebase, drafts a concise engineering plan (`plan_rN.md`) |
| **2. Cross-Review** | `codex exec` | `gpt-6.2-astra` (`xhigh` first audit → `high` re-reviews) | `read-only` + strict JSON Schema | Audits the plan against the real repo; loops feedback with Neon across persistent sessions until `APPROVED` |
| **3. Implement** | `codex exec` | `gpt-6.2-sol` (`high`) | `workspace-write` | Implements `consensus_plan.md` faithfully, runs verification checks, and writes `execution_report.md` |

### Key Design Principles
- **Two-way peer review**: Neon verifies every Astra issue against the codebase (`ACCEPT` / `ALTERNATIVE` / `REJECT` with `path:line` evidence) rather than complying blindly; Astra must withdraw refuted issues.
- **Persistent sessions**: Both `agy --conversation` and `codex exec resume` retain full context across review rounds.
- **Concise, non-redundant code**: Enforces minimal, clean designs and rejects unrequested backward-compatibility shims or boilerplate.
- **Human-in-the-loop**: Any stage pauses immediately (`NEEDS_HUMAN_INPUT`, exit code `3`) instead of guessing on genuinely uncertain, high-impact decisions, and resumes seamlessly with `--resume-run <run_dir> --guidance "<answer>"`.

## Installation

Requires `agy` and `codex` on `PATH` and logged in, plus Python 3.10+ (stdlib only, no third-party packages).

```bash
git clone https://github.com/zhushiL/co-dev-skill.git ~/.agents/skills/co-dev

# Expose to Antigravity (IDE / Desktop / agy CLI)
mkdir -p ~/.gemini/config/skills
ln -sfn ../../../.agents/skills/co-dev ~/.gemini/config/skills/co-dev

# Expose to Codex (CLI / App)
mkdir -p ~/.codex/skills
ln -sfn ../../.agents/skills/co-dev ~/.codex/skills/co-dev
```

## Usage

### Via Agent Chat
Start a new Antigravity or Codex session and mention `co-dev` or `协同开发`, e.g.:
- *"用 co-dev 协同开发：给项目增加 xxx 功能"*
- *"Use co-dev to plan and implement xxx (with --plan-only first)"*

### Direct CLI
```bash
# End-to-end collaborative development
python3 ~/.agents/skills/co-dev/scripts/co_dev.py \
  --workspace "/path/to/repo" \
  --task "Your requirement description"

# Plan + cross-review only (pause at consensus_plan.md before Sol edits code)
python3 ~/.agents/skills/co-dev/scripts/co_dev.py \
  --workspace "/path/to/repo" \
  --task-file "/path/to/spec.md" \
  --plan-only

# Resume after NEEDS_HUMAN_INPUT (exit 3), IMPASSE (exit 2), or --plan-only
python3 ~/.agents/skills/co-dev/scripts/co_dev.py \
  --resume-run "~/.cache/co-dev/runs/<run_id>" \
  --guidance "Your answer or arbitration"
```

### Exit Codes
- `0`: `COMPLETED` (or `CONSENSUS_REACHED` with `--plan-only`)
- `3`: `NEEDS_HUMAN_INPUT` — paused with concrete `questions` for the human
- `2`: `IMPASSE` — max rounds reached without consensus (refuses to execute unapproved plans)
- `1`: Runtime error (check `*.stderr.log` in the run directory)

## Repository Structure

```text
co-dev-skill/
├── SKILL.md                     # Skill definition & agent runbook
├── README.md                    # Overview & installation guide
├── scripts/
│   └── co_dev.py                # Self-contained Python 3 orchestrator
├── resources/
│   └── review_schema.json       # Strict JSON Schema for Astra verdicts
└── references/
    └── cli-flags.md             # Verified agy & codex CLI flags and resume rules
```
