#!/usr/bin/env python3
"""co-dev: Antigravity CLI plans, Codex CLI reviews until consensus, Codex CLI implements.

  Stage 1  agy   gemini-4-neon-high (--mode plan --sandbox)  drafts the plan
  Stage 2  codex gpt-6.2-astra, read-only                    audits (xhigh), re-reviews (high); feedback loops
                                                             back to the same agy conversation until APPROVED
  Stage 3  codex gpt-6.2-sol, high, workspace-write          implements the consensus plan

Exit codes: 0 completed (or consensus with --plan-only), 1 error, 2 impasse, 3 needs human input.
Every stopped run resumes with --resume-run <run_dir> [--guidance "<answer>"].
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any

SKILL_DIR = Path(__file__).resolve().parent.parent
REVIEW_SCHEMA = SKILL_DIR / "resources" / "review_schema.json"
RUNS_ROOT = Path.home() / ".cache" / "co-dev" / "runs"
EXIT_OK, EXIT_ERROR, EXIT_IMPASSE, EXIT_HUMAN = 0, 1, 2, 3

PRINCIPLES = """Engineering principles (apply strictly):
- Keep the design and code concise and well-structured; no redundant code, boilerplate, dead branches or speculative abstraction.
- Do NOT add backward-compatibility layers, legacy fallbacks or deprecation shims unless the requirement explicitly asks for them.
- If a genuinely uncertain, high-impact question cannot be resolved from the codebase (ambiguous behavior, breaking trade-off, contradictory requirement), do not guess: output a section titled exactly `## NEEDS_HUMAN_INPUT` with concise, concrete questions (offer options when useful) and stop. Omit that heading entirely when nothing is blocking."""

PLAN_SECTIONS = """Plan structure (Markdown):
1. Requirement analysis & scope (including what is out of scope)
2. Codebase grounding (verified files, symbols, data flow, constraints)
3. File-by-file changes (exact files, minimal interfaces, core logic)
4. Edge cases & risks (real failure modes only)
5. Implementation steps & verification (ordered steps, concrete test commands)
Keep it tight (aim for <= 120 lines): cite code as `path:line` instead of pasting it; show code only for new or changed interfaces.
Put the full plan in your reply itself; do not write it to an artifact such as implementation_plan.md."""


def now() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def log(msg: str) -> None:
    print(f"[co-dev {dt.datetime.now():%H:%M:%S}] {msg}", file=sys.stderr, flush=True)


def is_git_repo(path: Path) -> bool:
    res = subprocess.run(["git", "-C", str(path), "rev-parse", "--is-inside-work-tree"],
                         capture_output=True, text=True)
    return res.returncode == 0


class Run:
    """Run directory + persisted state.json."""

    def __init__(self, run_dir: Path, state: dict[str, Any]):
        self.dir = run_dir
        self.state = state
        self.workspace = Path(state["workspace"])
        self.skip_git = not is_git_repo(self.workspace)

    def path(self, name: str) -> Path:
        return self.dir / name

    def write(self, name: str, text: str) -> Path:
        p = self.path(name)
        p.write_text(text if text.endswith("\n") else text + "\n", encoding="utf-8")
        return p

    def save(self, **updates: Any) -> None:
        self.state.update(updates, updated_at=now())
        self.write("state.json", json.dumps(self.state, ensure_ascii=False, indent=2))


# ---------------------------------------------------------------- CLI calls

def run_cli(cmd: list[str], cwd: Path, log_path: Path, stdin: str | None, timeout: int) -> str:
    """Run a CLI, streaming stdout to log_path (tail -f friendly); return stdout."""
    err_path = log_path.with_suffix(".stderr.log")
    with open(log_path, "w", encoding="utf-8") as out, open(err_path, "w", encoding="utf-8") as err:
        err.write(f"# {json.dumps([c if len(c) < 200 else '<prompt>' for c in cmd])}\n")
        err.flush()
        try:
            proc = subprocess.run(cmd, cwd=cwd, input=stdin, stdout=out, stderr=err,
                                  text=True, timeout=timeout or None)
        except subprocess.TimeoutExpired:
            raise RuntimeError(f"`{cmd[0]}` timed out after {timeout}s (log: {log_path})")
    if proc.returncode != 0:
        tail = err_path.read_text(encoding="utf-8")[-800:]
        raise RuntimeError(f"`{cmd[0]}` exited {proc.returncode} (log: {err_path})\n{tail}")
    return log_path.read_text(encoding="utf-8")


def parse_agy_json(stdout: str) -> dict[str, Any]:
    for line in reversed(stdout.strip().splitlines()):
        try:
            data = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict) and "response" in data:
            return data
    raise ValueError(f"No JSON result in agy output:\n{stdout[-800:]}")


def parse_codex_jsonl(stdout: str) -> tuple[str | None, str]:
    thread_id, last_message = None, ""
    for line in stdout.splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(event, dict):
            continue
        if event.get("type") == "thread.started":
            thread_id = event.get("thread_id") or thread_id
        elif event.get("type") == "item.completed" and event.get("item", {}).get("type") == "agent_message":
            last_message = event["item"].get("text") or last_message
    return thread_id, last_message


def ask_neon(run: Run, rnd: int, prompt: str, timeout: int) -> str:
    run.write(f"neon_prompt_r{rnd}.md", prompt)
    conv = run.state["agy_conversation_id"]
    # Run shell commands automatically inside the OS sandbox while denying all
    # workspace writes, preventing headless `-p` mode from aborting with empty
    # output when Neon invokes read-only shell commands.
    agy_settings = json.dumps({
        "enableTerminalSandbox": True,
        "toolPermission": "proceed-in-sandbox",
        "permissions": {"deny": [f"write_file({run.workspace})"]},
    })
    cmd = ["agy", "-p", prompt, "--model", run.state["models"]["architect"],
           "--mode", "plan", "--sandbox", "--settings", agy_settings,
           "--output-format", "json"]
    if conv:
        cmd += ["--conversation", conv]
    data = parse_agy_json(run_cli(cmd, run.workspace, run.path(f"neon_r{rnd}.log"), None, timeout))
    response = str(data.get("response", "")).strip()
    if data.get("status") != "SUCCESS" or not response:
        detail = ""
        if denied := data.get("denied_actions"):
            detail += f" (denied_actions={denied})"
        if err := data.get("error"):
            detail += f" (error={err})"
        raise RuntimeError(f"agy returned status={data.get('status')} with empty/failed response{detail}")
    run.save(agy_conversation_id=data.get("conversation_id") or conv)
    return response


def run_codex(run: Run, *, role: str, prompt: str, name: str, sandbox: str, timeout: int,
              thread_id: str | None = None, schema: Path | None = None,
              extra: list[str] | None = None, effort: str | None = None) -> tuple[str, str | None]:
    """Fresh `codex exec` or `codex exec resume <thread_id>`; returns (final message, thread id)."""
    models = run.state["models"]
    effort = effort or models[role + "_effort"]
    opts = ["-m", models[role], "-c", f'model_reasoning_effort="{effort}"']
    if thread_id:  # resume accepts neither -C nor -s
        cmd = ["codex", "exec", "resume", thread_id, "-", *opts, "-c", f'sandbox_mode="{sandbox}"']
    else:
        cmd = ["codex", "exec", "-", "-C", str(run.workspace), *opts, "-s", sandbox, *(extra or [])]
    out_path = run.path(name)
    out_path.unlink(missing_ok=True)
    if schema:
        cmd += ["--output-schema", str(schema)]
    cmd += ["-o", str(out_path), "--json"]
    if run.skip_git:
        cmd.append("--skip-git-repo-check")
    run.write(f"{Path(name).stem}_prompt.md", prompt)
    events = run_cli(cmd, run.workspace, run.path(f"{Path(name).stem}.events.jsonl"), prompt, timeout)
    tid, last = parse_codex_jsonl(events)
    text = out_path.read_text(encoding="utf-8").strip() if out_path.exists() else ""
    return text or last.strip(), tid or thread_id


# ---------------------------------------------------------------- prompts

def clarifications(state: dict[str, Any]) -> str:
    if not state["human_qa"]:
        return ""
    lines = ["## Human clarifications (authoritative)"]
    for i, qa in enumerate(state["human_qa"], 1):
        qs = "".join(f"\n   - Q: {q}" for q in qa["questions"])
        lines.append(f"{i}. [{qa['stage']}]{qs}\n   Answer: {qa['answer']}")
    return "\n".join(lines) + "\n\n"


def neon_draft_prompt(run: Run, requirement: str) -> str:
    return f"""You are the Lead Architect (gemini-4-neon-high, Antigravity CLI) in a collaborative workflow. Your plan will be audited by gpt-6.2-astra (xhigh, Codex CLI) and then implemented by gpt-6.2-sol (Codex CLI).

Inspect the real codebase at `{run.workspace}` and write a rigorous, concise engineering plan. Do NOT modify any files. Prefer built-in file/search tools; shell commands run in a read-only sandbox (no network, no workspace writes — do not request unsandboxed execution). Ground every claim in verified file paths and symbols.

## Requirement
{requirement}

{clarifications(run.state)}{PLAN_SECTIONS}

{PRINCIPLES}

Respond with the complete Markdown plan only."""


def neon_followup_prompt(rnd: int, review: dict[str, Any] | None, answer: str | None) -> str:
    parts = [f"## Round {rnd}"]
    if answer:
        parts.append(f"### Human answer (authoritative)\n{answer}")
    if review:
        parts.append(f"""### Feedback from gpt-6.2-astra
```json
{json.dumps(review, ensure_ascii=False, indent=2)}
```
Astra is a peer, not an authority: check every issue against the code yourself before acting on it. For each issue id choose ACCEPT (apply its fix), ALTERNATIVE (the problem is real but a simpler or more correct fix exists; give it), or REJECT (the issue is wrong; cite concrete `path:line` evidence). Never accept an issue just to converge.
Start with `## Point-by-Point Response` (per issue id: decision + one-line justification; evidence for ALTERNATIVE/REJECT), then `## Revised Complete Plan` containing the full standalone plan.""")
    else:
        parts.append("Write the complete standalone plan.")
    parts += [PLAN_SECTIONS, PRINCIPLES, "Do NOT modify any files."]
    return "\n\n".join(parts)


REVIEW_RULES = """Return ONLY JSON matching the schema:
- APPROVED only when `blocking_issues` and `human_questions` are both empty.
- NEEDS_REVISION for real defects: codebase mismatch, bugs, missing integration points, over-engineering, redundant code or unrequested compatibility layers. Put style nits in `non_blocking_suggestions`.
- NEEDS_HUMAN_INPUT only for genuinely uncertain, high-impact decisions the codebase cannot settle; list concrete questions in `human_questions`.
- `consensus_conditions`: invariants, simplicity guardrails and test checks gpt-6.2-sol must honor.
- Converge fast: if every remaining issue has an unambiguous, local fix, APPROVE and put those fixes in `consensus_conditions` instead of requesting another round.
You are read-only: never modify files. Verify against the local repository with shell reads (`rg`, `sed -n`, `cat`), checking the claims the plan depends on rather than surveying unrelated code. Do not use web search unless the requirement explicitly depends on external facts."""


def astra_review_prompt(run: Run, requirement: str, rnd: int, plan: str) -> str:
    return f"""You are the Principal Reviewer (gpt-6.2-astra, xhigh, Codex CLI). gemini-4-neon-high (Antigravity CLI) drafted the plan below. Audit it against the REAL codebase at `{run.workspace}`: is it correct, complete, minimal and directly executable by gpt-6.2-sol?

## Requirement
{requirement}

{clarifications(run.state)}## Plan (round {rnd})
{plan}

This is the full audit: report ALL blocking issues in this single pass; later rounds only verify fixes.

{REVIEW_RULES}"""


def astra_followup_prompt(rnd: int, plan: str, answer: str | None) -> str:
    human = f"### Human answer (authoritative)\n{answer}\n\n" if answer else ""
    return f"""## Round {rnd} re-review
{human}gemini-4-neon-high revised the plan and responded to each prior issue (ACCEPT / ALTERNATIVE / REJECT). Verify in the code that accepted issues are truly resolved and alternative fixes are sound. For each REJECT, re-examine Neon's evidence honestly: withdraw the issue if Neon is right, keep it only with stronger counter-evidence. Do not re-audit unchanged parts: raise a new blocking issue only for a critical defect or a regression introduced by this revision.

### Revised plan
{plan}

{REVIEW_RULES}"""


def consensus_doc(run: Run, requirement: str, plan: str, review: dict[str, Any]) -> str:
    st, m = run.state, run.state["models"]
    bullets = lambda xs: "\n".join(f"- {x}" for x in xs) or "- None"  # noqa: E731
    return f"""# Consensus Plan

- Run: `{st['run_id']}` · Workspace: `{run.workspace}` · Rounds: {st['rounds_completed']}
- Architect: {m['architect']} (agy `{st['agy_conversation_id']}`)
- Reviewer: {m['reviewer']} / {m['reviewer_effort']} (codex `{st['astra_thread_id']}`)

## Requirement
{requirement}

{clarifications(st)}## Approved Plan
{plan}

## Mandatory Consensus Conditions
{bullets(review.get('consensus_conditions') or [])}

## Reviewer Summary
{review.get('summary', '')}

## Optional Suggestions
{bullets(review.get('non_blocking_suggestions') or [])}
"""


def sol_prompt(run: Run, consensus: str) -> str:
    return f"""You are the Implementation Engineer (gpt-6.2-sol, high, Codex CLI). gemini-4-neon-high and gpt-6.2-astra (xhigh) reached consensus on the plan below. Implement it faithfully in `{run.workspace}`.

{consensus}

## Execution rules
- Follow the plan and every Mandatory Consensus Condition; stay strictly in scope, no unrelated refactors.
- Run the planned verification (build/lint/tests) and fix failures your changes cause.
- If an unexpected repository fact forces a small deviation, make it and report it.

{PRINCIPLES}

Finish with a concise Markdown report: `## Changes` (per file), `## Verification` (commands + results), `## Deviations` (or `None`)."""


def sol_followup_prompt(answer: str) -> str:
    return f"""### Human answer (authoritative)
{answer}

Continue implementing the consensus plan under the same rules, run verification, and finish with the same report format. If another blocking uncertainty arises, stop with `## NEEDS_HUMAN_INPUT` again."""


# ---------------------------------------------------------------- helpers

def extract_human_questions(markdown: str) -> list[str]:
    """Questions listed under a `## NEEDS_HUMAN_INPUT` heading, if any."""
    questions, inside = [], False
    for line in markdown.splitlines():
        if re.match(r"^\s*#{1,3}\s*NEEDS_HUMAN_INPUT\s*$", line, re.IGNORECASE):
            inside = True
        elif inside and re.match(r"^\s*#{1,3}\s+\S", line):
            break
        elif inside:
            q = re.sub(r"^\s*(?:[-*+]|\d+[.)])\s+", "", line).strip()
            if q and q.lower().rstrip("。.") not in {"none", "n/a", "无", "暂无", "没有"}:
                questions.append(q)
    return questions


def normalize_review(review: dict[str, Any]) -> dict[str, Any]:
    """Make the verdict consistent with the issue lists."""
    review["human_questions"] = [q.strip() for q in review.get("human_questions") or [] if q.strip()]
    if review["human_questions"]:
        review["verdict"] = "NEEDS_HUMAN_INPUT"
    elif review.get("blocking_issues"):
        review["verdict"] = "NEEDS_REVISION"
    elif review.get("verdict") == "NEEDS_HUMAN_INPUT":
        review["human_questions"] = [review.get("summary") or "Please clarify the open ambiguity."]
    return review


def emit(payload: dict[str, Any]) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2))


def pause(run: Run, stage: str, questions: list[str], summary: str) -> int:
    run.save(status="NEEDS_HUMAN_INPUT", pause_stage=stage, pending_questions=questions)
    log(f"Paused at `{stage}` with {len(questions)} question(s) for the human.")
    emit({"status": "NEEDS_HUMAN_INPUT", "stage": stage, "summary": summary, "questions": questions,
          "run_dir": str(run.dir),
          "resume_command": f'python3 {Path(__file__).resolve()} --resume-run {run.dir} --guidance "<answer>"'})
    return EXIT_HUMAN


# ---------------------------------------------------------------- stages

def consensus_loop(run: Run, args: argparse.Namespace, requirement: str,
                   answer: str | None, stage: str | None) -> int | None:
    st = run.state
    first = st["rounds_completed"] + 1
    last = first + args.max_rounds - 1
    review_path = run.path(f"review_r{first - 1}.json")
    review = json.loads(review_path.read_text(encoding="utf-8")) if review_path.exists() else None

    for rnd in range(first, last + 1):
        # Architect: gemini-4-neon-high (same agy conversation across rounds)
        run.save(status=f"PLANNING_R{rnd}")
        log(f"[R{rnd}/{last}] Neon ({st['models']['architect']}) planning...")
        if st["agy_conversation_id"] is None:
            prompt = neon_draft_prompt(run, requirement)
        else:  # after a Neon-side pause it already has the last review
            send_review = review if not (rnd == first and stage == "architect") else None
            prompt = neon_followup_prompt(rnd, send_review, answer)
        t0 = time.monotonic()
        plan = ask_neon(run, rnd, prompt, args.plan_timeout)
        t1 = time.monotonic()
        run.write(f"plan_r{rnd}.md", plan)
        if questions := extract_human_questions(plan):
            return pause(run, "architect", questions, f"{st['models']['architect']} needs a decision (round {rnd}).")

        # Reviewer: gpt-6.2-astra, xhigh full audit then high re-reviews (same codex thread)
        run.save(status=f"REVIEWING_R{rnd}")
        tid = st["astra_thread_id"]
        models = st["models"]
        effort = models.get("rereview_effort", models["reviewer_effort"]) if tid else models["reviewer_effort"]
        log(f"[R{rnd}/{last}] Astra ({models['reviewer']}/{effort}) {'re-reviewing' if tid else 'auditing'}...")
        prompt = astra_followup_prompt(rnd, plan, answer) if tid else astra_review_prompt(run, requirement, rnd, plan)
        text, tid = run_codex(run, role="reviewer", prompt=prompt, name=f"review_r{rnd}.json", effort=effort,
                              sandbox="read-only", timeout=args.plan_timeout, thread_id=tid, schema=REVIEW_SCHEMA)
        review = normalize_review(json.loads(text))
        run.write(f"review_r{rnd}.json", json.dumps(review, ensure_ascii=False, indent=2))
        answer = None  # delivered to both agents
        neon_s, astra_s = round(t1 - t0), round(time.monotonic() - t1)
        st["rounds"].append({"round": rnd, "verdict": review["verdict"],
                             "blocking": len(review.get("blocking_issues") or []),
                             "neon_s": neon_s, "astra_s": astra_s,
                             "summary": review.get("summary", "")})
        run.save(astra_thread_id=tid, rounds_completed=rnd)
        log(f"[R{rnd}/{last}] Verdict: {review['verdict']} "
            f"({len(review.get('blocking_issues') or [])} blocking, {len(review['human_questions'])} questions; "
            f"neon {neon_s}s, astra {astra_s}s)")

        if review["verdict"] == "NEEDS_HUMAN_INPUT":
            return pause(run, "reviewer", review["human_questions"], review.get("summary", ""))
        if review["verdict"] == "APPROVED":
            path = run.write("consensus_plan.md", consensus_doc(run, requirement, plan, review))
            run.save(consensus=True, status="CONSENSUS_REACHED")
            log(f"Consensus reached in {rnd} round(s): {path}")
            return None

    run.save(status="IMPASSE")
    log(f"No consensus after {st['rounds_completed']} rounds; refusing to execute an unapproved plan.")
    emit({"status": "IMPASSE", "run_dir": str(run.dir), "rounds_completed": st["rounds_completed"],
          "remaining_blocking_issues": (review or {}).get("blocking_issues", []),
          "resume_command": f'python3 {Path(__file__).resolve()} --resume-run {run.dir} --guidance "<arbitration>"'})
    return EXIT_IMPASSE


def execute(run: Run, args: argparse.Namespace, answer: str | None, stage: str | None) -> int:
    st = run.state
    resume = stage == "executor" and st.get("sol_thread_id")
    run.save(status="EXECUTING")
    log(f"Sol ({st['models']['executor']}/{st['models']['executor_effort']}, {args.executor_sandbox}) implementing...")
    if resume:
        prompt, extra = sol_followup_prompt(answer or ""), None
    else:
        consensus = run.path("consensus_plan.md").read_text(encoding="utf-8")
        prompt = sol_prompt(run, consensus)
        extra = (["--approve-for-me"] if args.approve_for_me else []) + (["--worktree"] if args.worktree else [])
    report, tid = run_codex(run, role="executor", prompt=prompt, name="execution_report.md",
                            sandbox=args.executor_sandbox, timeout=args.exec_timeout,
                            thread_id=st["sol_thread_id"] if resume else None, extra=extra)
    run.save(sol_thread_id=tid)
    if questions := extract_human_questions(report):
        return pause(run, "executor", questions, f"{st['models']['executor']} needs a decision during implementation.")

    changed = "" if run.skip_git else subprocess.run(
        ["git", "-C", str(run.workspace), "status", "--short"], capture_output=True, text=True).stdout.strip()
    run.save(status="COMPLETED")
    log(f"Done: {run.path('execution_report.md')}")
    emit({"status": "COMPLETED", "run_dir": str(run.dir), "rounds_to_consensus": st["rounds_completed"],
          "consensus_plan": str(run.path("consensus_plan.md")),
          "execution_report": str(run.path("execution_report.md")),
          "changed_files": changed.splitlines(), "report_preview": report[:1500]})
    return EXIT_OK


# ---------------------------------------------------------------- entry

def parse_args(argv: list[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    src = p.add_mutually_exclusive_group()
    src.add_argument("--task", help="Requirement text")
    src.add_argument("--task-file", type=Path, help="File containing the requirement")
    src.add_argument("--resume-run", type=Path, help="Resume a stopped run directory")
    p.add_argument("--workspace", type=Path, default=Path.cwd(), help="Target repository (default: cwd)")
    p.add_argument("--guidance", help="Human answer / arbitration / extra constraints")
    p.add_argument("--max-rounds", type=int, default=5, help="Neon<->Astra rounds per invocation (default 5)")
    p.add_argument("--plan-only", action="store_true", help="Stop after consensus, before Sol edits code")
    p.add_argument("--executor-sandbox", default="workspace-write", choices=["workspace-write", "danger-full-access"])
    p.add_argument("--approve-for-me", action="store_true", help="Pass --approve-for-me to Sol")
    p.add_argument("--worktree", action="store_true", help="Run Sol in a new managed git worktree")
    p.add_argument("--plan-timeout", type=int, default=1800, help="Seconds per Neon/Astra turn (0 = none)")
    p.add_argument("--exec-timeout", type=int, default=0, help="Seconds for the Sol run (0 = none)")
    p.add_argument("--state-dir", type=Path, help=f"Run directory (default: {RUNS_ROOT}/<run_id>)")
    p.add_argument("--architect-model", default="gemini-4-neon-high")
    p.add_argument("--reviewer-model", default="gpt-6.2-astra")
    p.add_argument("--reviewer-effort", default="xhigh", help="Astra effort for the first full audit")
    p.add_argument("--rereview-effort", default="high", help="Astra effort for re-review rounds")
    p.add_argument("--executor-model", default="gpt-6.2-sol")
    p.add_argument("--executor-effort", default="high")
    p.add_argument("--dry-run", action="store_true", help="Validate setup and print config without side effects")
    args = p.parse_args(argv)
    if not (args.task or args.task_file or args.resume_run):
        p.error("one of --task, --task-file or --resume-run is required")
    return args


def new_run(args: argparse.Namespace) -> tuple[Run, str]:
    workspace = args.workspace.expanduser().resolve()
    if not workspace.is_dir():
        raise FileNotFoundError(f"Workspace not found: {workspace}")
    requirement = (args.task_file.read_text(encoding="utf-8") if args.task_file else args.task).strip()
    slug = re.sub(r"[^a-z0-9]+", "-", workspace.name.lower()).strip("-")[:24] or "ws"
    run_id = f"{slug}-{dt.datetime.now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:6]}"
    run_dir = (args.state_dir or RUNS_ROOT / run_id).expanduser().resolve()
    state = {
        "run_id": run_id, "created_at": now(), "workspace": str(workspace), "status": "INITIALIZED",
        "models": {"architect": args.architect_model, "reviewer": args.reviewer_model,
                   "reviewer_effort": args.reviewer_effort, "rereview_effort": args.rereview_effort,
                   "executor": args.executor_model,
                   "executor_effort": args.executor_effort},
        "agy_conversation_id": None, "astra_thread_id": None, "sol_thread_id": None,
        "rounds_completed": 0, "rounds": [], "consensus": False,
        "human_qa": [], "pending_questions": [], "pause_stage": None,
    }
    return Run(run_dir, state), requirement


def main(argv: list[str]) -> int:
    args = parse_args(argv)
    missing = [b for b in ("agy", "codex") if not shutil.which(b)]
    if missing:
        raise FileNotFoundError(f"CLI not found in PATH: {', '.join(missing)}")

    if args.resume_run:
        run_dir = args.resume_run.expanduser().resolve()
        run = Run(run_dir, json.loads((run_dir / "state.json").read_text(encoding="utf-8")))
        requirement = run.path("requirement.md").read_text(encoding="utf-8").strip()
    else:
        run, requirement = new_run(args)

    if args.dry_run:
        emit({"dry_run": True, "workspace": str(run.workspace), "git_repo": not run.skip_git,
              "run_dir": str(run.dir), "status": run.state["status"], "models": run.state["models"],
              "agy": shutil.which("agy"), "codex": shutil.which("codex"), "schema": str(REVIEW_SCHEMA)})
        return EXIT_OK

    if not args.resume_run:
        run.dir.mkdir(parents=True, exist_ok=True)
        run.write("requirement.md", requirement)
    log(f"Run dir: {run.dir}  (tail -f {run.dir}/*.log *.jsonl for live progress)")

    st = run.state
    if st["status"] == "NEEDS_HUMAN_INPUT" and not args.guidance:
        raise ValueError(f"Run is waiting for a human answer; pass --guidance. Questions: {st['pending_questions']}")
    answer, stage = None, None
    if args.guidance:
        answer, stage = args.guidance.strip(), st["pause_stage"]
        st["human_qa"].append({"stage": stage or "user", "questions": st["pending_questions"], "answer": answer})
    run.save(pending_questions=[], pause_stage=None)

    try:
        if not st["consensus"]:
            code = consensus_loop(run, args, requirement, answer, stage)
            if code is not None:
                return code
            answer, stage = None, None
        if args.plan_only:
            emit({"status": "CONSENSUS_REACHED", "run_dir": str(run.dir),
                  "consensus_plan": str(run.path("consensus_plan.md")),
                  "execute_command": f"python3 {Path(__file__).resolve()} --resume-run {run.dir}"})
            return EXIT_OK
        return execute(run, args, answer, stage)
    except Exception as exc:
        run.save(status="FAILED", error=str(exc))
        raise


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except KeyboardInterrupt:
        sys.exit(130)
    except Exception as exc:  # noqa: BLE001
        log(f"ERROR: {exc}")
        sys.exit(EXIT_ERROR)
