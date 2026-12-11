#!/usr/bin/env python3
"""Agent harness: a local MCP (stdio) server that lets any MCP client
(Claude Code, Antigravity agy, ...) delegate work to other models by calling
the official `claude` and `agy` CLIs in headless mode.

Standard library only (Python 3.9+). No credentials are read or copied: each
CLI uses its own cached login.

Tools: list_models, delegate, delegate_parallel, review, run_pipeline
"""
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
SERVER_CWD = os.path.realpath(os.getcwd())

DEFAULTS = {
    "max_parallel": 4,
    "max_tasks_per_call": 8,
    "max_steps_per_pipeline": 12,
    "timeout_seconds": 600,
    "max_depth": 2,
    "max_output_chars": 50000,
    "runs_dir": "runs",
    "allowed_roots": [],
    "claude": {
        "command": "claude",
        "read_only_permission_mode": "plan",
        "write_permission_mode": "acceptEdits",
        "max_budget_usd": None,
    },
    "agy": {
        "command": "agy",
        "read_only_flags": ["--mode", "plan"],
        "write_flags": [],
        "print_timeout": "600s",
    },
    "models": {},
    "roles": {},
    "read_only_roles": ["plan", "review", "research", "write"],
}


def log(*a):
    print("[agent-harness]", *a, file=sys.stderr, flush=True)


def load_config():
    cfg = json.loads(json.dumps(DEFAULTS))
    path = os.environ.get("HARNESS_CONFIG") or os.path.join(HERE, "config.json")
    try:
        with open(path, "r", encoding="utf-8") as f:
            user = json.load(f)
    except FileNotFoundError:
        user = {}
    for k, v in user.items():
        if isinstance(v, dict) and isinstance(cfg.get(k), dict) and k not in ("models", "roles"):
            cfg[k].update(v)
        else:
            cfg[k] = v
    return cfg


CFG = load_config()


# --------------------------------------------------------------------------
# CLI plumbing
# --------------------------------------------------------------------------

def resolve_exe(provider):
    """Return the argv prefix for a CLI as a list, or None if it is not found.

    HARNESS_<PROVIDER>_CMD or config "command" may be a plain program name/path
    or a JSON list such as ["python", "C:/tools/stub.py"] (program plus fixed args).
    """
    raw = os.environ.get("HARNESS_%s_CMD" % provider.upper()) or CFG[provider]["command"]
    if isinstance(raw, str) and raw.lstrip().startswith("["):
        try:
            raw = json.loads(raw)
        except ValueError:
            return None
    parts = list(raw) if isinstance(raw, (list, tuple)) else [raw]
    if not parts:
        return None
    first = shutil.which(parts[0])
    if not first:
        return None
    return [first] + [str(x) for x in parts[1:]]


def allowed_roots():
    roots = CFG.get("allowed_roots") or [SERVER_CWD]
    return [os.path.realpath(os.path.expanduser(r)) for r in roots]


def check_cwd(cwd):
    if not cwd:
        cwd = (CFG.get("allowed_roots") or [SERVER_CWD])[0]
    real = os.path.realpath(os.path.expanduser(cwd))
    if not os.path.isdir(real):
        raise ValueError("cwd is not a directory: %s" % cwd)
    for root in allowed_roots():
        try:
            if os.path.commonpath([real, root]) == root:
                return real
        except ValueError:  # different drives on Windows
            continue
    raise ValueError("cwd %s is outside the allowed roots %s" % (real, allowed_roots()))


def current_depth():
    try:
        return int(os.environ.get("HARNESS_DEPTH", "0"))
    except ValueError:
        return 0


def parse_output(provider, stdout):
    """Return (text, cost, is_error) from a CLI's stdout."""
    s = (stdout or "").strip()
    if not s:
        return "", None, False
    try:
        d = json.loads(s)
    except ValueError:
        return s, None, False
    if isinstance(d, dict):
        text = d.get("result")
        if text is None:
            text = d.get("response")
        if text is None:
            text = d.get("text")
        if text is None:
            text = s
        cost = d.get("total_cost_usd")
        status = str(d.get("status", "")).upper()
        failed = bool(d.get("is_error")) or (status not in ("", "SUCCESS"))
        return str(text), cost, failed
    return s, None, False


def build_command(model_name, prompt, read_only, effort=None):
    m = CFG["models"][model_name]
    provider = m["provider"]
    exe = resolve_exe(provider)
    if not exe:
        raise FileNotFoundError("%s CLI not found on PATH (needed for model '%s')" % (provider, model_name))
    if provider == "claude":
        c = CFG["claude"]
        argv = exe + ["-p", "--model", m["id"], "--output-format", "json",
                "--no-session-persistence",
                "--permission-mode",
                c["read_only_permission_mode"] if read_only else c["write_permission_mode"]]
        eff = effort or m.get("effort")
        if eff:
            argv += ["--effort", eff]
        if c.get("max_budget_usd"):
            argv += ["--max-budget-usd", str(c["max_budget_usd"])]
        return argv, prompt  # prompt goes through stdin: safe for any characters
    if provider == "agy":
        if exe[0].lower().endswith((".cmd", ".bat")):
            raise RuntimeError("agy resolved to a .cmd/.bat wrapper (%s); cmd.exe would mangle the prompt. "
                               "Point agy.command in config.json at agy.exe." % exe[0])
        a = CFG["agy"]
        argv = exe + ["-p", prompt, "--model", m["id"], "--output-format", "json",
                "--print-timeout", str(a.get("print_timeout", "600s"))]
        eff = effort or m.get("effort")
        if eff:
            argv += ["--effort", eff]
        argv += list(a["read_only_flags"] if read_only else a["write_flags"])
        return argv, None
    raise ValueError("unknown provider %s" % provider)


def run_model(model_name, prompt, cwd, read_only, timeout, effort=None):
    """Run one model once. Never raises; always returns a result dict."""
    t0 = time.time()
    res = {"model": model_name, "ok": False, "text": "", "error": None, "cost_usd": None, "seconds": 0}
    if current_depth() >= int(CFG["max_depth"]):
        res["error"] = "max delegation depth reached (HARNESS_DEPTH=%d)" % current_depth()
        return res
    try:
        argv, stdin_text = build_command(model_name, prompt, read_only, effort)
        env = dict(os.environ)
        env["HARNESS_DEPTH"] = str(current_depth() + 1)
        p = subprocess.run(argv, input=stdin_text, stdin=None if stdin_text is not None else subprocess.DEVNULL,
                           capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=timeout, cwd=cwd, env=env)
        text, cost, is_err = parse_output(CFG["models"][model_name]["provider"], p.stdout)
        res["cost_usd"] = cost
        if p.returncode != 0 or is_err:
            res["error"] = "exit %s: %s" % (p.returncode, (text or p.stderr or "").strip()[:800])
        elif not text.strip():
            res["error"] = ("empty output from %s (exit 0). For agy this is a known non-TTY issue; "
                            "see README 'Troubleshooting'." % model_name)
        else:
            res["ok"] = True
            limit = int(CFG["max_output_chars"])
            if len(text) > limit:
                text = text[:limit] + "\n[truncated %d chars]" % (len(text) - limit)
            res["text"] = text
    except subprocess.TimeoutExpired:
        res["error"] = "timeout after %ss" % timeout
    except Exception as e:  # noqa: BLE001 - report every failure to the caller
        res["error"] = "%s: %s" % (type(e).__name__, e)
    res["seconds"] = round(time.time() - t0, 1)
    return res


def available(model_name):
    m = CFG["models"].get(model_name)
    return bool(m) and resolve_exe(m["provider"]) is not None


def candidates(role=None, model=None, avoid_family=None):
    if model:
        if model not in CFG["models"]:
            raise ValueError("unknown model '%s'. Known: %s" % (model, ", ".join(CFG["models"])))
        return [model]
    if role not in CFG["roles"]:
        raise ValueError("unknown role '%s'. Known: %s" % (role, ", ".join(CFG["roles"])))
    names = [n for n in CFG["roles"][role] if n in CFG["models"]]
    if avoid_family:
        names.sort(key=lambda n: CFG["models"][n].get("family") == avoid_family)  # stable: others first
    return names


def run_task(task):
    """task: {prompt, role?, model?, cwd?, effort?, read_only?, timeout?, avoid_family?}"""
    prompt = task.get("prompt")
    if not prompt or not isinstance(prompt, str):
        return {"ok": False, "error": "task needs a 'prompt' string", "attempts": []}
    try:
        cwd = check_cwd(task.get("cwd"))
        names = candidates(task.get("role"), task.get("model"), task.get("avoid_family"))
    except ValueError as e:
        return {"ok": False, "error": str(e), "attempts": []}
    if "read_only" in task and task["read_only"] is not None:
        read_only = bool(task["read_only"])
    elif task.get("role"):
        read_only = task["role"] in CFG["read_only_roles"]
    else:
        read_only = True  # a bare model call is read-only unless the caller opts out
    timeout = int(task.get("timeout") or CFG["timeout_seconds"])
    attempts = []
    for n in names:
        if not available(n):
            attempts.append({"model": n, "ok": False, "error": "CLI not installed", "seconds": 0})
            continue
        r = run_model(n, prompt, cwd, read_only, timeout, task.get("effort"))
        attempts.append({k: r[k] for k in ("model", "ok", "error", "seconds", "cost_usd")})
        if r["ok"]:
            return {"ok": True, "model": n, "text": r["text"], "read_only": read_only, "attempts": attempts}
    return {"ok": False, "error": "all candidates failed", "read_only": read_only, "attempts": attempts}


def run_many(tasks):
    if len(tasks) > int(CFG["max_tasks_per_call"]):
        raise ValueError("too many tasks (%d > %d)" % (len(tasks), CFG["max_tasks_per_call"]))
    with ThreadPoolExecutor(max_workers=int(CFG["max_parallel"])) as ex:
        return list(ex.map(run_task, tasks))


# --------------------------------------------------------------------------
# Tool implementations
# --------------------------------------------------------------------------

def fmt_result(r, label=None):
    head = ("[%s] " % label) if label else ""
    if r["ok"]:
        return "%s(model: %s%s)\n%s" % (head, r["model"], ", read-only" if r.get("read_only") else "", r["text"])
    tried = "; ".join("%s: %s" % (a["model"], a.get("error") or "ok") for a in r.get("attempts", []))
    return "%sFAILED: %s. Tried: %s" % (head, r.get("error"), tried or "nothing")


def tool_list_models(_args):
    rows = []
    for n, m in CFG["models"].items():
        rows.append("%-12s provider=%-6s id=%-24s family=%-7s cli=%s" % (
            n, m["provider"], m["id"], m.get("family", "?"),
            "found" if available(n) else "MISSING"))
    roles = ["%-13s -> %s%s" % (r, " > ".join(v), "  (read-only)" if r in CFG["read_only_roles"] else "")
             for r, v in CFG["roles"].items()]
    return "Models:\n" + "\n".join(rows) + "\n\nRoles (first available is used, rest are fallbacks):\n" + "\n".join(roles) + \
        "\n\nDepth: %d/%d. Allowed roots: %s" % (current_depth(), CFG["max_depth"], ", ".join(allowed_roots()))


def tool_delegate(args):
    r = run_task(args)
    return fmt_result(r), not r["ok"]


def tool_delegate_parallel(args):
    tasks = args.get("tasks")
    if not isinstance(tasks, list) or not tasks:
        raise ValueError("'tasks' must be a non-empty list")
    results = run_many(tasks)
    out = [fmt_result(r, t.get("label") or "task %d" % (i + 1)) for i, (t, r) in enumerate(zip(tasks, results))]
    return "\n\n---\n\n".join(out), not all(r["ok"] for r in results)


def tool_review(args):
    content = args.get("content", "")
    goal = args.get("goal", "")
    producer = args.get("produced_by") or ""
    family = CFG["models"].get(producer, {}).get("family") if producer in CFG["models"] else args.get("produced_family")
    prompt = ("TASK-TYPE: review\nYou are an independent reviewer. List only concrete problems (bugs, wrong facts, "
              "missed requirements, risks). If there are none, say 'No problems found'.\n\nGOAL:\n%s\n\nWORK TO REVIEW:\n%s"
              % (goal, content))
    r = run_task({"role": "review", "prompt": prompt, "cwd": args.get("cwd"), "avoid_family": family})
    return fmt_result(r), not r["ok"]


def extract_json(text):
    m = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    cand = m.group(1) if m else text
    try:
        return json.loads(cand)
    except ValueError:
        pass
    i, j = text.find("{"), text.rfind("}")
    if i != -1 and j > i:
        return json.loads(text[i:j + 1])
    raise ValueError("no JSON found")


PLAN_INSTRUCTIONS = (
    "Return ONLY a JSON object, no prose, with this shape:\n"
    '{"summary": "...", "risks": ["..."], "steps": [{"id": "s1", "title": "...", '
    '"instruction": "self-contained instruction for an executor", "difficulty": "hard|routine", '
    '"depends_on": [], "done_when": "..."}]}\n'
    "Rules: at most %d steps; ids unique; depends_on lists earlier ids only; steps with no dependency can run in "
    "parallel; each instruction must be specific enough for another model to follow without further design; "
    "use difficulty 'hard' only for steps that need real reasoning."
)


def get_json(role, prompt, cwd, avoid_family=None, retries=1):
    last = None
    for attempt in range(retries + 1):
        p = prompt if attempt == 0 else prompt + "\n\nYour previous answer was not valid JSON. Return ONLY the JSON object."
        r = run_task({"role": role, "prompt": p, "cwd": cwd, "avoid_family": avoid_family})
        if not r["ok"]:
            last = r
            continue
        try:
            return extract_json(r["text"]), r
        except ValueError:
            last = r
    raise RuntimeError("could not get JSON from role '%s': %s" % (role, (last or {}).get("error") or "invalid JSON"))


def validate_plan(plan, max_steps):
    steps = plan.get("steps")
    if not isinstance(steps, list) or not steps:
        raise ValueError("plan has no steps")
    if len(steps) > max_steps:
        raise ValueError("plan has %d steps (limit %d)" % (len(steps), max_steps))
    ids = []
    for s in steps:
        if not s.get("id") or not s.get("instruction"):
            raise ValueError("every step needs id and instruction")
        if s["id"] in ids:
            raise ValueError("duplicate step id %s" % s["id"])
        for d in s.get("depends_on") or []:
            if d not in ids:
                raise ValueError("step %s depends on unknown or later step %s" % (s["id"], d))
        ids.append(s["id"])
    return steps


def tool_run_pipeline(args):
    goal = args.get("goal")
    if not goal:
        raise ValueError("'goal' is required")
    cwd = check_cwd(args.get("cwd"))
    context = args.get("context", "")
    max_steps = min(int(args.get("max_steps") or CFG["max_steps_per_pipeline"]), int(CFG["max_steps_per_pipeline"]))
    run = {"id": time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6], "goal": goal, "events": []}

    def ev(kind, **kw):
        kw.update(kind=kind, t=round(time.time(), 1))
        run["events"].append(kw)

    # 1. research (optional, parallel, read-only)
    qs = args.get("research_questions") or []
    if qs:
        rs = run_many([{"role": "research", "cwd": cwd,
                        "prompt": "TASK-TYPE: research\nAnswer concisely with sources or file paths.\n\nQUESTION:\n" + q}
                       for q in qs])
        for q, r in zip(qs, rs):
            context += "\n\n[research] %s\n%s" % (q, r["text"] if r["ok"] else "(failed: %s)" % r.get("error"))
            ev("research", question=q, ok=r["ok"], model=r.get("model"))

    # 2. plan
    plan_prompt = ("TASK-TYPE: plan\nYou are the planner. Design the work; do not do it.\n\nGOAL:\n%s\n\nCONTEXT:\n%s\n\n%s"
                   % (goal, context or "(none)", PLAN_INSTRUCTIONS % max_steps))
    plan, pr = get_json("plan", plan_prompt, cwd)
    ev("plan", model=pr["model"], steps=len(plan.get("steps", [])))
    steps = validate_plan(plan, max_steps)

    # 3. cross-check by the other model family (optional)
    if not args.get("skip_crosscheck"):
        fam = CFG["models"][pr["model"]].get("family")
        cc_prompt = ("TASK-TYPE: crosscheck\nReview this plan against the goal. Return ONLY JSON: "
                     '{"ok": true|false, "problems": ["concrete problem", ...]}\n\nGOAL:\n%s\n\nPLAN:\n%s'
                     % (goal, json.dumps(plan, indent=1)))
        try:
            cc, cr = get_json("review", cc_prompt, cwd, avoid_family=fam)
            ev("crosscheck", model=cr["model"], ok=bool(cc.get("ok")), problems=cc.get("problems"))
            if not cc.get("ok") and cc.get("problems"):
                rev_prompt = plan_prompt + "\n\nA reviewer found these problems with your earlier plan; fix them:\n" + \
                    "\n".join("- %s" % p for p in cc["problems"]) + "\n\nEARLIER PLAN:\n" + json.dumps(plan)
                plan, pr = get_json("plan", rev_prompt, cwd)
                steps = validate_plan(plan, max_steps)
                ev("replan", model=pr["model"], steps=len(steps))
        except Exception as e:  # noqa: BLE001 - cross-check is advisory
            ev("crosscheck_skipped", error=str(e))

    # 4. execute in dependency waves
    done, outputs, status = set(), {}, {}
    remaining = list(steps)
    while remaining:
        blocked = [s for s in remaining
                   if any(status.get(d) in ("failed", "skipped") for d in (s.get("depends_on") or []))]
        for s in blocked:
            status[s["id"]] = "skipped"
            outputs[s["id"]] = "SKIPPED: a dependency failed"
            done.add(s["id"])
            remaining.remove(s)
        wave = [s for s in remaining if all(d in done for d in (s.get("depends_on") or []))]
        if not wave:
            if remaining:
                for s in remaining:
                    status[s["id"]] = "skipped"
                raise_msg = "unresolvable dependencies"
                ev("stuck", error=raise_msg)
            break
        tasks = []
        for s in wave:
            dep_text = "\n".join("[%s output]\n%s" % (d, outputs.get(d, "")[:4000]) for d in (s.get("depends_on") or []))
            role = "deep_execute" if s.get("difficulty") == "hard" else "execute"
            tasks.append({"role": role, "cwd": cwd, "prompt": (
                "TASK-TYPE: execute\nYou are an executor. Follow the plan step exactly; do not redesign. "
                "Report what you changed and how you verified it.\n\nOVERALL GOAL:\n%s\n\nPLAN SUMMARY:\n%s\n\n"
                "YOUR STEP (%s: %s):\n%s\n\nDONE WHEN:\n%s\n\n%s" % (
                    goal, plan.get("summary", ""), s["id"], s.get("title", ""), s["instruction"],
                    s.get("done_when", "the instruction is satisfied"), dep_text))})
        results = run_many(tasks)
        for s, r in zip(wave, results):
            status[s["id"]] = "ok" if r["ok"] else "failed"
            outputs[s["id"]] = r["text"] if r["ok"] else "FAILED: %s" % r.get("error")
            ev("step", id=s["id"], status=status[s["id"]], model=r.get("model"), attempts=r.get("attempts"))
            done.add(s["id"])
            remaining.remove(s)

    # 5. verify: a model from another family checks each step against the plan and the real files
    verdicts = {}
    exec_models = [x.get("model") for x in run["events"] if x["kind"] == "step" and x.get("model")]
    exec_fams = [CFG["models"][m].get("family") for m in exec_models if m in CFG["models"]]
    exec_fam = max(set(exec_fams), key=exec_fams.count) if exec_fams else None
    do_verify = CFG.get("verify", True) and not args.get("skip_verify")

    def verify(step_list, again=False):
        body = "\n\n".join(
            "## %s %s [run status: %s]\nINSTRUCTION:\n%s\nDONE WHEN:\n%s\nEXECUTOR REPORT:\n%s" % (
                s["id"], s.get("title", ""), status.get(s["id"]), s["instruction"],
                s.get("done_when", "the instruction is satisfied"), outputs.get(s["id"], "")[:3000])
            for s in step_list)
        vp = ("TASK-TYPE: verify\n%sYou are an independent verifier. Do not trust the executor reports: open and "
              "read the files in the working folder and check each step against its instruction and DONE WHEN. "
              "You cannot change files. Return ONLY JSON:\n"
              '{"steps": [{"id": "s1", "verdict": "verified|mismatch|unverified", '
              '"evidence": "what you checked in the files", "fix": "exact correction needed (for mismatch)"}], '
              '"missing": ["requirement of the goal that no step covers"]}\n'
              "Use verified only when you saw it in the files; mismatch when the files contradict the instruction "
              "or the executor report; unverified when you could not check it (for example it needs running code)."
              "\n\nGOAL:\n%s\n\nSTEPS:\n%s" % ("RE-VERIFY after rework.\n" if again else "", goal, body))
        res, vr = get_json("review", vp, cwd, avoid_family=exec_fam)
        got = {}
        for item in res.get("steps") or []:
            if isinstance(item, dict) and item.get("id"):
                v = str(item.get("verdict", "unverified")).lower()
                got[item["id"]] = {"verdict": v if v in ("verified", "mismatch", "unverified") else "unverified",
                                   "evidence": item.get("evidence", ""), "fix": item.get("fix", "")}
        ev("verify", model=vr["model"], again=again,
           verdicts={k: x["verdict"] for k, x in got.items()}, missing=res.get("missing") or [])
        return got, res.get("missing") or []

    missing = []
    if do_verify:
        ran = [s for s in steps if status.get(s["id"]) == "ok"]
        try:
            if ran:
                verdicts, missing = verify(ran)
            # 6. rework each mismatched step once, then verify those steps again
            bad = [s for s in ran if verdicts.get(s["id"], {}).get("verdict") == "mismatch"]
            for _round in range(int(CFG.get("max_rework_rounds", 1))):
                if not bad:
                    break
                tasks = []
                for s in bad:
                    role = "deep_execute" if s.get("difficulty") == "hard" else "execute"
                    tasks.append({"role": role, "cwd": cwd, "prompt": (
                        "TASK-TYPE: execute\nYou are an executor fixing a step that a verifier rejected. Change "
                        "the files so the step meets its instruction exactly. Report what you changed.\n\n"
                        "OVERALL GOAL:\n%s\n\nSTEP (%s: %s):\n%s\n\nDONE WHEN:\n%s\n\nVERIFIER FOUND:\n%s\n\n"
                        "REQUIRED FIX:\n%s" % (goal, s["id"], s.get("title", ""), s["instruction"],
                                               s.get("done_when", "the instruction is satisfied"),
                                               verdicts[s["id"]].get("evidence", ""), verdicts[s["id"]].get("fix", "")))})
                results = run_many(tasks)
                for s, r in zip(bad, results):
                    ev("rework", id=s["id"], ok=r["ok"], model=r.get("model"))
                    if r["ok"]:
                        outputs[s["id"]] = r["text"]
                    else:
                        status[s["id"]] = "failed"
                        outputs[s["id"]] += "\nREWORK FAILED: %s" % r.get("error")
                again = [s for s in bad if status.get(s["id"]) == "ok"]
                if again:
                    v2, _ = verify(again, again=True)
                    verdicts.update(v2)
                bad = [s for s in again if verdicts.get(s["id"], {}).get("verdict") == "mismatch"]
        except Exception as e:  # noqa: BLE001 - keep the results, mark them unverified
            ev("verify_failed", error=str(e))
            for s in steps:
                verdicts.setdefault(s["id"], {"verdict": "unverified", "evidence": "verifier failed: %s" % e, "fix": ""})
    for s in steps:
        verdicts.setdefault(s["id"], {"verdict": "unverified" if status.get(s["id"]) == "ok" else "-",
                                      "evidence": "" if do_verify else "verification skipped", "fix": ""})

    # 7. report, based on the verifier's findings rather than the executors' claims
    summary_in = "\n\n".join(
        "## %s %s [run: %s, verifier: %s]\nVERIFIER EVIDENCE: %s\nEXECUTOR REPORT (unchecked claims):\n%s" % (
            s["id"], s.get("title", ""), status.get(s["id"], "?"), verdicts[s["id"]]["verdict"],
            verdicts[s["id"]].get("evidence", ""), outputs.get(s["id"], "(not run)")[:3000]) for s in steps)
    if missing:
        summary_in += "\n\nGOAL REQUIREMENTS NO STEP COVERED:\n" + "\n".join("- %s" % m for m in missing)
    rep = run_task({"role": "write", "cwd": cwd, "prompt": (
        "TASK-TYPE: report\nWrite a short final report for the user: result first, then each step. Base every "
        "claim on the VERIFIER verdicts and evidence. Executor reports are unchecked claims: never state them as "
        "facts. List clearly what is unverified, what was reworked, and any goal requirement no step covered."
        "\n\nGOAL:\n%s\n\nRESULTS:\n%s" % (goal, summary_in))})
    ev("report", ok=rep["ok"], model=rep.get("model"))

    failed = [i for i, v in status.items()
              if v != "ok" or verdicts.get(i, {}).get("verdict") == "mismatch"]
    run["status"] = status
    run["verdicts"] = {k: v["verdict"] for k, v in verdicts.items()}
    run["missing"] = missing
    run_dir = os.path.join(HERE, CFG["runs_dir"]) if not os.path.isabs(CFG["runs_dir"]) else CFG["runs_dir"]
    try:
        os.makedirs(run_dir, exist_ok=True)
        path = os.path.join(run_dir, run["id"] + ".json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump({**run, "plan": plan, "outputs": outputs}, f, indent=1)
    except OSError as e:
        path = "(could not save run log: %s)" % e
    table = "\n".join("  %s  %-8s %-11s %s" % (s["id"], status.get(s["id"], "?"),
                                              verdicts[s["id"]]["verdict"], s.get("title", "")) for s in steps)
    text = (rep["text"] if rep["ok"] else "(report model failed: %s)\n\n%s" % (rep.get("error"), summary_in))
    text += "\n\nSteps (id, run status, verifier verdict, title):\n" + table
    if missing:
        text += "\n\nNot covered by any step:\n" + "\n".join("  - %s" % m for m in missing)
    text += "\n\nRun log: " + path
    if failed:
        text += "\nNeeds attention: %s. Send the failures back to the planner (run_pipeline again with them as context)." % ", ".join(failed)
    return text, bool(failed)


# --------------------------------------------------------------------------
# MCP (JSON-RPC over stdio, newline-delimited)
# --------------------------------------------------------------------------

TASK_PROPS = {
    "prompt": {"type": "string", "description": "Self-contained instruction. The subagent cannot see this conversation."},
    "role": {"type": "string", "description": "plan | review | deep_execute | execute | research | write | light"},
    "model": {"type": "string", "description": "Exact model name from list_models. Use instead of role to force a model."},
    "cwd": {"type": "string", "description": "Working folder (must be inside the allowed roots). Default: the server's folder."},
    "effort": {"type": "string", "description": "Claude effort override: low|medium|high|xhigh|max"},
    "read_only": {"type": "boolean", "description": "Default: true for read-only roles and for bare model calls; false for execute roles."},
    "timeout": {"type": "integer", "description": "Seconds."},
}

TOOLS = [
    {"name": "list_models", "description": "Show configured models, whether each CLI is installed, and the role-to-model routing.",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "delegate", "description": "Run one subtask on another model (by role or by model name). Returns its answer. "
     "Falls back to the next model in the role's list if one fails.",
     "inputSchema": {"type": "object", "properties": TASK_PROPS, "required": ["prompt"]}},
    {"name": "delegate_parallel", "description": "Run several independent subtasks at the same time (each like delegate).",
     "inputSchema": {"type": "object", "properties": {"tasks": {"type": "array", "items": {
         "type": "object", "properties": dict(TASK_PROPS, label={"type": "string"}), "required": ["prompt"]}}},
         "required": ["tasks"]}},
    {"name": "review", "description": "Independent review of some work by a model from the other family than the one that produced it.",
     "inputSchema": {"type": "object", "properties": {
         "content": {"type": "string"}, "goal": {"type": "string"},
         "produced_by": {"type": "string", "description": "Model name that produced the work (to pick the other family)."},
         "cwd": {"type": "string"}}, "required": ["content", "goal"]}},
    {"name": "run_pipeline", "description": "Full pipeline: optional parallel research, plan (planner model), cross-check by the other "
     "model family, execute steps in parallel waves (hard steps to deep_execute, routine to execute), verify each step "
     "against the plan and the real files with a model from another family (mismatched steps are reworked once), "
     "then a report based on the verifier's findings. "
     "Saves a run log.",
     "inputSchema": {"type": "object", "properties": {
         "goal": {"type": "string"}, "context": {"type": "string"},
         "research_questions": {"type": "array", "items": {"type": "string"}},
         "cwd": {"type": "string"}, "max_steps": {"type": "integer"}, "skip_crosscheck": {"type": "boolean"},
         "skip_verify": {"type": "boolean", "description": "Skip the post-execution verification and rework."}},
         "required": ["goal"]}},
]

HANDLERS = {
    "list_models": lambda a: (tool_list_models(a), False),
    "delegate": tool_delegate,
    "delegate_parallel": tool_delegate_parallel,
    "review": tool_review,
    "run_pipeline": tool_run_pipeline,
}

_write_lock = threading.Lock()


def send(obj):
    line = json.dumps(obj, ensure_ascii=False)
    with _write_lock:
        sys.stdout.write(line + "\n")
        sys.stdout.flush()


def call_tool(name, args):
    if name not in HANDLERS:
        raise ValueError("unknown tool %s" % name)
    out = HANDLERS[name](args or {})
    text, is_err = out if isinstance(out, tuple) else (out, False)
    return {"content": [{"type": "text", "text": text}], "isError": bool(is_err)}


def handle(msg):
    mid = msg.get("id")
    method = msg.get("method")
    if method == "initialize":
        ver = (msg.get("params") or {}).get("protocolVersion") or "2024-11-05"
        send({"jsonrpc": "2.0", "id": mid, "result": {
            "protocolVersion": ver, "capabilities": {"tools": {}},
            "serverInfo": {"name": "agent-harness", "version": "1.0.0"}}})
    elif method == "ping":
        send({"jsonrpc": "2.0", "id": mid, "result": {}})
    elif method == "tools/list":
        send({"jsonrpc": "2.0", "id": mid, "result": {"tools": TOOLS}})
    elif method == "tools/call":
        p = msg.get("params") or {}
        try:
            send({"jsonrpc": "2.0", "id": mid, "result": call_tool(p.get("name"), p.get("arguments"))})
        except Exception as e:  # noqa: BLE001
            send({"jsonrpc": "2.0", "id": mid, "result": {
                "content": [{"type": "text", "text": "Error: %s" % e}], "isError": True}})
    elif mid is not None:
        send({"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "method not found: %s" % method}})
    # notifications (no id) are ignored


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if hasattr(sys.stdin, "reconfigure"):
        sys.stdin.reconfigure(encoding="utf-8")
    log("started; cwd=%s depth=%d" % (SERVER_CWD, current_depth()))
    pool = ThreadPoolExecutor(max_workers=8)
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        pool.submit(handle, msg)  # tool calls can be long; do not block the reader
    pool.shutdown(wait=True)


if __name__ == "__main__":
    main()
