---
name: co-dev
description: >-
  Collaborative development across Antigravity CLI (`agy`) and Codex CLI (`codex`):
  gemini-4-neon-high drafts a concise plan, gpt-6.2-astra (xhigh) audits it against the
  real codebase and loops feedback back until both agree, then gpt-6.2-sol (high)
  implements the consensus plan with minimal, non-redundant code and no unrequested
  compatibility layers; any stage pauses to ask the human when genuinely uncertain.
  Use when the user asks for "协同开发", "co-dev", "Neon + Astra + Sol", or wants
  antigravity and codex to plan, cross-review and implement a task together.
---

# Co-Dev: Antigravity CLI × Codex CLI

| Stage | CLI | Model | Mode | Output |
| :--- | :--- | :--- | :--- | :--- |
| 1. Plan | `agy` | `gemini-4-neon-high` | `--mode plan --sandbox`, read-only | `plan_rN.md` |
| 2. Review | `codex exec` | `gpt-6.2-astra`, effort `xhigh` (first audit) → `high` (re-reviews) | `read-only`, JSON schema | `review_rN.json` |
| 3. Implement | `codex exec` | `gpt-6.2-sol`, effort `high` | `workspace-write` | `execution_report.md` |

Neon and Astra each keep **one persistent session** across rounds (`agy --conversation`, `codex exec resume`), so feedback and revisions build on full context. Review is two-way: Neon judges every Astra issue against the code (ACCEPT / ALTERNATIVE / REJECT with `path:line` evidence) instead of complying blindly, and Astra must withdraw issues Neon refutes. Sol only runs after Astra returns `APPROVED` with zero blocking issues.

Principles injected into every stage: concise, well-structured code; no redundant code or speculative abstraction; no backward-compatibility shims unless requested; and **ask the human instead of guessing** on genuinely uncertain, high-impact questions.

## Procedure

1. **Clarify first.** Confirm the target repo and a clear requirement. If the requirement itself has an obvious high-impact ambiguity, ask the user before starting.

2. **Run** [co_dev.py](./scripts/co_dev.py). It can take a long time (xhigh review + implementation), so run it as a background command and wait for completion rather than polling:
   ```bash
   python3 ~/.agents/skills/co-dev/scripts/co_dev.py \
     --workspace "/path/to/repo" --task "<requirement>"     # or --task-file spec.md
   ```
   Useful flags: `--plan-only` (stop after consensus for user review), `--max-rounds N` (default 5 per invocation), `--worktree` (Sol works in a separate git worktree), `--executor-sandbox danger-full-access` / `--approve-for-me` (only if the user wants broader permissions), `--dry-run` (check setup, no side effects).
   The first stderr line prints the run dir; `tail -f <run_dir>/*.log <run_dir>/*.jsonl` shows live progress.

3. **Handle the exit code** (stdout is a JSON summary):

   | Exit | Status | What to do |
   | :--- | :--- | :--- |
   | `0` | `COMPLETED` | Read `execution_report.md` and `consensus_plan.md`, check `changed_files` / `git diff`, then report rounds needed, key plan changes from review, files changed and verification results. |
   | `0` | `CONSENSUS_REACHED` (`--plan-only`) | Show `consensus_plan.md`; on approval run the `execute_command`. |
   | `3` | `NEEDS_HUMAN_INPUT` | Ask the user the `questions` (use multiple-choice when options are clear). Resume with `--resume-run <run_dir> --guidance "<answer>"`; the answer goes back into the same paused session (Neon, Astra or Sol). |
   | `2` | `IMPASSE` | Never bypass consensus. Show `remaining_blocking_issues`, get the user's arbitration, resume with `--resume-run <run_dir> --guidance "<decision>"`. |
   | `1` | error / `FAILED` | Read the `*.stderr.log` named in the error, fix the cause, then `--resume-run <run_dir>` retries from the failed stage. |

## Run artifacts

Stored in `~/.cache/co-dev/runs/<run_id>/` (outside the repo): `requirement.md`, `neon_prompt_rN.md`, `plan_rN.md`, `review_rN.json`, `consensus_plan.md`, `execution_report.md`, raw CLI logs, and `state.json` (session ids, rounds with per-round `neon_s`/`astra_s` timings, human Q&A history, status).

## Troubleshooting

- `agy`/`codex` must be on `PATH` and logged in. If they fail with permission errors inside an agent sandbox (they read `~/.gemini/antigravity-cli/` and `~/.codex/`), run the command outside the sandbox.
- CLI flags, session-resume rules and model ids: [cli-flags.md](./references/cli-flags.md). Review output contract: [review_schema.json](./resources/review_schema.json).
