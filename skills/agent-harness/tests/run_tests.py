#!/usr/bin/env python3
"""End-to-end test using stub `claude` and `agy` programs (no real models, no cost).
Run: python tests/run_tests.py
"""
import json
import os
import stat
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SERVER = os.path.join(ROOT, "scripts", "agent_harness_mcp.py")

STUB_CLAUDE = r'''#!/usr/bin/env python3
import sys, json
args = sys.argv[1:]
prompt = sys.stdin.read()
model = args[args.index("--model") + 1]
def out(t): print(json.dumps({"result": t, "is_error": False, "total_cost_usd": 0.01}))
if "TASK-TYPE: plan" in prompt:
    out(json.dumps({"summary": "demo", "risks": [], "steps": [
        {"id": "s1", "title": "one", "instruction": "do one", "difficulty": "routine", "depends_on": []},
        {"id": "s2", "title": "two", "instruction": "do two", "difficulty": "hard", "depends_on": []},
        {"id": "s3", "title": "three", "instruction": "combine", "difficulty": "routine", "depends_on": ["s1", "s2"]}]}))
elif "FAILME" in prompt:
    print("boom", file=sys.stderr); sys.exit(2)
else:
    mode = args[args.index("--permission-mode") + 1]
    out("claude:%s:%s:%s" % (model, mode, prompt.split("TASK-TYPE:")[-1].split()[0] if "TASK-TYPE:" in prompt else "plain"))
'''

STUB_AGY = r'''#!/usr/bin/env python3
import sys, json
args = sys.argv[1:]
prompt = args[args.index("-p") + 1]
model = args[args.index("--model") + 1]
def out(t): print(json.dumps({"response": t}))
if "TASK-TYPE: crosscheck" in prompt:
    out(json.dumps({"ok": True, "problems": []}))
else:
    ro = "--mode" in args
    out("agy:%s:%s" % (model, "ro" if ro else "rw"))
'''


def write_exe(path, body):
    with open(path, "w") as f:
        f.write(body)
    os.chmod(path, os.stat(path).st_mode | stat.S_IEXEC)


class Client:
    def __init__(self, env, cwd):
        self.p = subprocess.Popen([sys.executable, SERVER], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, text=True, env=env, cwd=cwd)
        self.n = 0

    def rpc(self, method, params=None):
        self.n += 1
        self.p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": self.n, "method": method, "params": params or {}}) + "\n")
        self.p.stdin.flush()
        return json.loads(self.p.stdout.readline())

    def tool(self, name, args=None):
        r = self.rpc("tools/call", {"name": name, "arguments": args or {}})["result"]
        return r["content"][0]["text"], r["isError"]

    def close(self):
        self.p.stdin.close()
        self.p.wait(timeout=10)


def check(cond, msg):
    print(("PASS " if cond else "FAIL ") + msg)
    if not cond:
        check.failed += 1


check.failed = 0


def main():
    tmp = tempfile.mkdtemp()
    bindir = os.path.join(tmp, "bin")
    os.makedirs(bindir)
    write_exe(os.path.join(bindir, "claude"), STUB_CLAUDE)
    write_exe(os.path.join(bindir, "agy"), STUB_AGY)
    work = os.path.join(tmp, "work")
    os.makedirs(work)
    env = dict(os.environ, PATH=bindir + os.pathsep + os.environ["PATH"])
    c = Client(env, work)

    r = c.rpc("initialize", {"protocolVersion": "2025-03-26"})
    check(r["result"]["serverInfo"]["name"] == "agent-harness", "initialize")
    names = [t["name"] for t in c.rpc("tools/list")["result"]["tools"]]
    check(names == ["list_models", "delegate", "delegate_parallel", "review", "run_pipeline"], "tools/list")

    t, e = c.tool("list_models")
    check("neon" in t and "MISSING" not in t, "list_models finds both CLIs")

    t, e = c.tool("delegate", {"role": "plan", "prompt": "TASK-TYPE: x hello"})
    check("claude:opus:plan" in t, "plan role -> opus in read-only (plan) permission mode: " + t.splitlines()[-1])
    t, e = c.tool("delegate", {"role": "execute", "prompt": "hi"})
    check("agy:gemini-4-carbon-medium:rw" in t, "execute role -> carbon, write mode")
    t, e = c.tool("delegate", {"model": "neon", "prompt": "hi"})
    check("agy:gemini-4-neon-medium:ro" in t, "bare model call is read-only by default")

    t, e = c.tool("delegate", {"role": "plan", "prompt": "FAILME"})
    check("agy:gemini-4-neon" in t, "fallback to next model when first fails: " + t.splitlines()[0])

    t, e = c.tool("delegate", {"role": "execute", "prompt": "x", "cwd": "/"})
    check(e is True and "outside the allowed roots" in t, "cwd outside allowed roots is refused")

    t, e = c.tool("delegate_parallel", {"tasks": [
        {"role": "research", "prompt": "a", "label": "A"}, {"role": "light", "prompt": "b", "label": "B"}]})
    check("[A]" in t and "[B]" in t and e is False, "delegate_parallel returns both")

    t, e = c.tool("review", {"content": "code", "goal": "g", "produced_by": "opus"})
    check("agy:" in t, "review by other family than producer")

    t, e = c.tool("run_pipeline", {"goal": "demo goal"})
    check(e is False and "s3" in t and "Run log:" in t, "run_pipeline completes: " + t.splitlines()[-1])
    check(all(x in t for x in ("s1  ok", "s2  ok", "s3  ok")), "all three steps ok (waves: s1+s2 parallel, then s3)")
    runs = os.path.join(ROOT, "scripts", "runs")
    log = sorted(os.listdir(runs))[-1]
    d = json.load(open(os.path.join(runs, log)))
    kinds = [x["kind"] for x in d["events"]]
    check(kinds[:2] == ["plan", "crosscheck"] and kinds[-1] == "report", "events order: " + ",".join(kinds))
    models = {x["id"]: x["model"] for x in d["events"] if x["kind"] == "step"}
    check(models["s2"] == "neon" and models["s1"] == "carbon", "hard step -> neon, routine -> carbon")
    os.remove(os.path.join(runs, log))
    try:
        os.rmdir(runs)
    except OSError:
        pass

    # depth guard
    c.close()
    env2 = dict(env, HARNESS_DEPTH="2")
    c2 = Client(env2, work)
    c2.rpc("initialize")
    t, e = c2.tool("delegate", {"role": "plan", "prompt": "x"})
    check("max delegation depth" in t, "recursion guard at depth 2")
    c2.close()

    # missing CLI
    env3 = dict(env, PATH=os.path.dirname(sys.executable))
    c3 = Client(env3, work)
    c3.rpc("initialize")
    t, e = c3.tool("delegate", {"role": "plan", "prompt": "x"})
    check(e is True and "CLI not installed" in t, "missing CLIs reported clearly")
    c3.close()

    print("\n%s" % ("ALL PASSED" if not check.failed else "%d FAILED" % check.failed))
    sys.exit(1 if check.failed else 0)


if __name__ == "__main__":
    main()
