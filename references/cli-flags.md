# CLI Reference (verified 2026-12-02)

## Models

| Role | CLI | Flags |
| :--- | :--- | :--- |
| Architect | `agy` | `--model gemini-4-neon-high --mode plan --sandbox --settings ...` (read-only sandbox) |
| Reviewer | `codex` | `-m gpt-6.2-astra -c model_reasoning_effort="xhigh"` (round 1; re-reviews use `high`, see `--rereview-effort`), sandbox `read-only` |
| Executor | `codex` | `-m gpt-6.2-sol -c model_reasoning_effort="high"`, sandbox `workspace-write` |

List available ids with `agy models` and `~/.codex/models_cache.json`.

## agy

```bash
agy -p "<prompt>" --model gemini-4-neon-high --mode plan --sandbox \
  --settings '{"enableTerminalSandbox":true,"toolPermission":"proceed-in-sandbox","permissions":{"deny":["write_file(<repo>)"]}}' \
  --output-format json [--conversation <id>]
```
- stdout is one JSON line: `{"conversation_id", "status": "SUCCESS", "response", "usage", ...}`.
- `--conversation <id>` continues the same session (verified to retain context).
- `--sandbox` + `toolPermission: "proceed-in-sandbox"` + `permissions.deny: ["write_file(<repo>)"]` lets Neon execute read-only shell commands (`git`, `rg`, `ls`, etc.) inside the OS sandbox while blocking workspace writes at the OS level, avoiding headless `-p` auto-deny aborts (`response: ""`, `denied_actions: [{"action":"command"}]`) without modifying `~/.gemini/antigravity-cli/settings.json`.
- Do not add `--disable-slash-commands`: it silently disables `--mode plan`.

## codex

Fresh session:
```bash
codex exec - -C <repo> -m <model> -c model_reasoning_effort="<effort>" -s <sandbox> \
  [--output-schema review_schema.json] -o <out_file> --json < prompt.md
```
Resume a session:
```bash
codex exec resume <thread_id> - -m <model> -c model_reasoning_effort="<effort>" \
  -c sandbox_mode="<sandbox>" [--output-schema ...] -o <out_file> --json < prompt.md
```
- The first JSONL event is `{"type":"thread.started","thread_id":...}` (same id on resume).
- `-o` writes the final message; with `--output-schema` it is schema-valid JSON.
- `resume` accepts neither `-C` nor `-s` (use the cwd and `-c sandbox_mode=`), nor `--approve-for-me`.
- Add `--skip-git-repo-check` outside git repos (the script does this automatically).
- `failed to refresh available models: request timed out` on stderr is harmless.
