# agent-harness

A local MCP server that lets Claude Code and Antigravity (agy) call each other's models as tools. It runs the official `claude` and `agy` CLIs in headless mode, so each uses its own login. It never reads or copies any credentials.

- Python 3.9+, standard library only. No `pip install`.
- Windows, macOS and Linux.

## Files

```
agent-harness/
  SKILL.md                      the skill (tells the model when and how to use the tools)
  README.md
  scripts/agent_harness_mcp.py  the MCP server
  scripts/config.json           models, roles, limits (edit this)
  tests/run_tests.py            end-to-end test with stub CLIs (no cost)
```

## 1. Check the CLIs

```
claude --version
agy --version
agy -p "say hi" --output-format json
```

Both must work, and `agy` must have been signed in once interactively (headless mode uses the cached login).

## 2. Check the model ids in config.json

Open `scripts/config.json`.

- Claude models use aliases (`opus`, `sonnet`, `haiku`) at `"effort": "medium"`. Change `effort` per model if you want another level.
- **agy model ids are my best guess** (`gemini-4-neon-medium`, `gemini-4-carbon-medium`; the `-medium` suffix is how agy models carry the thinking effort). The documentation does not list them. Open `agy`, run `/model`, and copy the exact names your plan offers into the `id` fields. If a model is not on your plan, delete it from `roles` and the fallback takes over.
- Run `agy -p "hi" --model <id> --output-format json` for each id to confirm it works.

## 3. Test it (optional, free)

```
python tests/run_tests.py
```

It uses fake `claude` and `agy` programs and should end with `ALL PASSED`.

## 4. Register the server

Use the full path to the script. On Windows use forward slashes or double the backslashes.

**Claude Code**

```
claude mcp add agent-harness -- python C:/Users/YOU/path/agent-harness/scripts/agent_harness_mcp.py
```

Start Claude Code from your project folder. The harness only allows work inside the folder it was started in (see `allowed_roots` below).

**Antigravity (agy)**

Add a stdio MCP server in agy's MCP settings (Customizations > MCP in the app), with:

- command: `python`
- args: `C:/Users/YOU/path/agent-harness/scripts/agent_harness_mcp.py`

I could not confirm agy's exact config file format, so use its MCP settings screen or its docs for the file syntax.

**The skill**

Copy the whole `agent-harness` folder into:

- Claude Code: `~/.claude/skills/` (all projects) or `.claude/skills/` (one project)
- Antigravity: `.agents/skills/` (one project) or `~/.gemini/config/skills/` (all projects)

## 5. Use it

Ask for a big task, or call it by name: `use agent-harness to ...`. The model will call `list_models` first, then `delegate`, `delegate_parallel`, `review` or `run_pipeline`.

## What the pipeline does

1. Optional research questions run in parallel on Sonnet (read-only).
2. Opus writes a JSON plan: steps, dependencies, difficulty.
3. Neon cross-checks the plan. If it finds problems, Opus revises once.
4. Steps run in waves. Steps with no dependencies run together. Hard steps go to Neon, routine steps to Carbon. A step that fails falls back to the next model in its role. Steps that depend on a failed step are skipped.
5. Verification. A model from the other family than most executors (Opus when the executors were Gemini) reads the real files and marks each step `verified`, `mismatch` or `unverified`. It also lists goal requirements that no step covered. It runs read-only, so anything that needs running code (for example test results) stays `unverified`.
6. Rework. Each `mismatch` step goes back to an executor once with the verifier's fix, then is verified again. A step still `mismatch` after that is listed under "Needs attention".
7. Sonnet writes the report from the verifier's verdicts, not from the executors' own claims. A run log with plan, outputs and verdicts is saved in `scripts/runs/`. Pass `skip_verify: true` to skip steps 5 and 6.

## Safety limits (config.json)

| Setting | Default | Meaning |
|---|---|---|
| `allowed_roots` | empty = the folder the server starts in | Delegated work cannot use any other folder. |
| `max_parallel` | 4 | Models running at once. |
| `max_tasks_per_call` | 8 | Tasks in one `delegate_parallel`. |
| `max_steps_per_pipeline` | 12 | Plan size limit. |
| `max_depth` | 2 | A delegated model cannot delegate again beyond this. |
| `timeout_seconds` | 600 | Per subtask. |
| `claude.max_budget_usd` | none | Set a dollar cap per Claude call. |
| `verify` | true | Run the verification step in `run_pipeline`. |
| `max_rework_rounds` | 1 | Times a mismatched step is sent back for a fix. |

Read-only roles run Claude with `--permission-mode plan` and agy with `--mode plan`. Edit roles run Claude with `acceptEdits`. The harness never uses a skip-permissions flag.

## Troubleshooting

- **agy returns empty output.** There is a known upstream bug where `agy -p` prints nothing when its output is piped (not a terminal). If you hit it, check for a newer agy, or put a wrapper such as the `agy-headless-bridge` package in front and set `agy.command` to it. The harness reports this case as "empty output" and falls back to the next model.
- **agy edit steps hang or are refused.** In headless mode agy may wait for approval. Add narrow allow rules in `~/.gemini/antigravity-cli/settings.json` (for example `"permissions": {"allow": ["command(git)", "command(npm test)"]}`) rather than skipping permissions.
- **"agy resolved to a .cmd wrapper".** Point `agy.command` at `agy.exe`. The harness refuses `.cmd` files because `cmd.exe` mangles prompts.
- **"cwd is outside the allowed roots".** Start the client from your project folder, or list folders in `allowed_roots`.
- Terms of use: the harness calls the unmodified official CLIs and does not touch their credentials. Check your own plan's terms for automated use.

## Windows notes

- `HARNESS_CLAUDE_CMD` / `HARNESS_AGY_CMD` (or `command` in `scripts/config.json`) can be a program path or a JSON list with fixed arguments, for example `["python", "C:/tools/agy_wrapper.py"]`.
- `claude` can be `claude.exe` or `claude.cmd` (the prompt goes through stdin). `agy` must resolve to an `.exe`, because its prompt is passed as an argument and `cmd.exe` would mangle it.
- The tests run stub CLIs as `python stub.py`, so they work on Windows without any real model installed.
