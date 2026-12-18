#!/usr/bin/env python3
"""Supplementary experiments for the push/pull GitOps stand (reuses bench/run.py helpers).

E5  polling interval: Argo CD timeout.reconciliation T = 30 s and 60 s (jitter T/2, same ratio as 120/60).
    For each T: 10 min idle (resource cost) + E1 poll, N = 10, 10 reps, pre-commit delay U(0, 2T+J).
E6  failures (N = 10, 3 reps each):
    git-down-early / git-down-late  pull: Gitea stopped, deployment deleted 5 s / 200 s later.
                                    Does selfHeal still work without Git? Recovery after Git is back.
    ci-down                         push: Jenkins stopped, change pushed, Jenkins started again.
                                    Is the change delivered without a new commit?
    controller-down                 hybrid: application-controller scaled to 0, change pushed, scaled back.
    webhook-lost                    hybrid: argocd-server (webhook receiver) down at push time.
                                    Does polling still deliver the change?
Usage: extra.py [--out results/extra] [--only e5|e6] [--resume]
"""
import argparse, json, pathlib, random, subprocess, sys, time

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import run as R  # noqa: E402

N = 10
PLAN = dict(e1_reps=10, e1_n=(N,), idle=600, settle=120, cooldown=15, poll_jitter=None,
            f_reps=3, f_wait=180, git_late=200, ci_down_wait=120, ci_after_wait=180, ctrl_down_wait=60)
INTERVALS = (30, 60)
BASE_T, BASE_J = 120, 60
PULL, PUSH = "gitops-pull", "gitops-push"


def cooldown(plan, variant):
    d = plan["cooldown"] + (random.uniform(0, plan["poll_jitter"]) if variant.startswith("poll") else 0.0)
    time.sleep(d)
    return d


R.cooldown = cooldown   # e1_deploy looks it up at call time


def set_poll(t, j):
    patch = {"data": {"timeout.reconciliation": f"{t}s", "timeout.reconciliation.jitter": f"{j}s"}}
    R.kubectl(PULL, "-n", "argocd", "patch", "cm", "argocd-cm", "--type", "merge", "-p", json.dumps(patch))
    # controller and repo-server read these keys as env vars at start: restart both
    R.kubectl(PULL, "-n", "argocd", "rollout", "restart", "sts/argocd-application-controller", "deploy/argocd-repo-server")
    for w in ("sts/argocd-application-controller", "deploy/argocd-repo-server"):
        R.kubectl(PULL, "-n", "argocd", "rollout", "status", w, "--timeout=300s")
    R.wait_argocd()
    env = R.kubectl(PULL, "-n", "argocd", "exec", "argocd-application-controller-0", "--",
                    "sh", "-c", "echo $ARGOCD_RECONCILIATION_TIMEOUT $ARGOCD_RECONCILIATION_JITTER").stdout.strip()
    R.log(f"argocd poll -> T={t}s J={j}s (controller env: {env})")
    if env != f"{t}s {j}s":
        raise RuntimeError(f"poll interval not applied: {env}")


def scale(kind, name, n):
    R.kubectl(PULL, "-n", "argocd", "scale", f"{kind}/{name}", f"--replicas={n}")
    if n == 0:
        R.kubectl(PULL, "-n", "argocd", "wait", "--for=delete", "pod", "-l",
                  f"app.kubernetes.io/name={name}", "--timeout=120s", check=False)


def app_status():
    app = json.loads(R.kubectl(PULL, "-n", "argocd", "get", "application", "apps-pull", "-o", "json").stdout)
    st = app.get("status", {})
    cond = ";".join(f"{c['type']}: {c.get('message', '')[:120]}" for c in st.get("conditions", []))
    return f"{st.get('sync', {}).get('status')}/{st.get('health', {}).get('status')} {cond}".strip()


def gitea_up():
    R.docker("start", "gitea")
    for _ in range(120):
        if subprocess.run(["curl", "-fs", "http://127.0.0.1:3000/api/healthz"], capture_output=True).returncode == 0:
            return
        time.sleep(1)
    raise RuntimeError("gitea did not come back")


def frow(scenario, rep, **kw):
    # one CSV per scenario: columns differ, and R.write fixes the header from the first row
    R.write(f"e6_{scenario.replace('-', '_')}", dict(experiment="E6", scenario=scenario, rep=rep, **kw))
    R.log(f"E6 {scenario:16} rep={rep} " + " ".join(f"{k}={round(v, 1) if isinstance(v, float) else v}"
                                                   for k, v in kw.items() if k != "argo_status"))


# ---------------------------------------------------------------- E6 failures
def f_git_down(plan, late):
    scen = "git-down-late" if late else "git-down-early"
    repo, tag = R.VARIANTS["poll"]["repo"], None
    R.webhook("off")
    R.converge("poll", N)
    tag = R.repo_tag(repo)
    for rep in range(1, plan["f_reps"] + 1):
        if R.done_already("e6_failures", scen, rep):
            continue
        R.phase(f"e6-{scen}")
        R.reset_autoheal(repo)                       # no self-heal backoff left from earlier reps
        R.docker("stop", "gitea")
        t_down = time.time()
        time.sleep(plan["git_late"] if late else 5)
        t0 = time.time()
        R.apply_drift(PULL, "delete", "app-01", tag)
        spec_s, ready_s = R.wait_one(PULL, "app-01", tag, t0, plan["f_wait"])
        status = app_status()
        t_up = time.time()
        gitea_up()
        after_spec = after_ready = None
        if ready_s is None:
            after_spec, after_ready = R.wait_one(PULL, "app-01", tag, t_up, 600)
        frow(scen, rep, git_down_before_drift_s=t0 - t_down, healed_while_git_down=ready_s is not None,
             spec_restored_s=spec_s, ready_s=ready_s, after_git_up_spec_s=after_spec,
             after_git_up_ready_s=after_ready, argo_status=status)
        R.converge("poll", N)


def f_ci_down(plan):
    repo = R.VARIANTS["push"]["repo"]
    R.converge("push", N)
    for rep in range(1, plan["f_reps"] + 1):
        if R.done_already("e6_failures", "ci-down", rep):
            continue
        R.phase("e6-ci-down")
        R.docker("stop", "jenkins")
        new = R.other(R.repo_tag(repo))
        R.set_tag(repo, new)
        R.commit(repo, f"e6 ci-down rep={rep}")
        t0, _ = R.push(repo)
        during = R.wait_state(PUSH, N, new, R.GOOD_PROBE, t0, timeout=plan["ci_down_wait"])
        t_up = time.time()
        R.docker("start", "jenkins")
        for _ in range(120):
            try:
                R.jenkins_api("/api/json?tree=mode")
                break
            except Exception:
                time.sleep(2)
        jenkins_s = time.time() - t_up
        after = R.wait_state(PUSH, N, new, R.GOOD_PROBE, time.time(), timeout=plan["ci_after_wait"])
        frow("ci-down", rep, delivered_while_ci_down=not during["timeout"],
             jenkins_restart_s=jenkins_s, delivered_after_ci_up=not after["timeout"],
             after_ci_up_ready_s=after["ready_s"], lost_change=after["timeout"])
        R.converge("push", N)        # setup commit delivers the stuck change (not measured)


def f_argo_component(plan, scen, kind, name, down_wait):
    repo = R.VARIANTS["hybrid"]["repo"]
    R.webhook("on")
    R.converge("hybrid", N)
    for rep in range(1, plan["f_reps"] + 1):
        if R.done_already("e6_failures", scen, rep):
            continue
        R.phase(f"e6-{scen}")
        scale(kind, name, 0)
        new = R.other(R.repo_tag(repo))
        R.set_tag(repo, new)
        R.commit(repo, f"e6 {scen} rep={rep}")
        t0, _ = R.push(repo)
        during = R.wait_state(PULL, N, new, R.GOOD_PROBE, t0, timeout=down_wait)
        t_up = time.time()
        scale(kind, name, 1)
        R.wait_argocd()
        res = R.wait_state(PULL, N, new, R.GOOD_PROBE, t0, timeout=900)
        frow(scen, rep, component_down_s=t_up - t0, delivered_while_down=not during["timeout"],
             ready_from_push_s=res["ready_s"],
             ready_after_restore_s=res["ready_s"] and res["ready_s"] - (t_up - t0), argo_status=app_status())
        if res["timeout"]:
            R.converge("hybrid", N)


# ---------------------------------------------------------------- E5 polling interval
def e5_interval(plan, t):
    j = t // 2
    variant = f"poll{t}"
    R.VARIANTS[variant] = dict(R.VARIANTS["poll"])
    p = dict(plan, poll_jitter=2 * t + j)
    todo = [r for r in range(1, p["e1_reps"] + 1) if not R.done_already("e1_deploy", variant, N, r)]
    idle_done = R.DONE.get("phases", {}).get(f"e3-idle-pull-T{t}", 0) >= p["idle"] / 15 * 0.8
    if not todo and idle_done:
        R.log(f"skip E5 T={t}: already measured")
        return
    set_poll(t, j)
    R.webhook("off")
    R.phase(f"settle-pull-T{t}")
    time.sleep(p["settle"])
    R.e3_idle(p, f"pull-T{t}")
    R.e1_deploy(p, variant)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(R.ROOT / "results/extra"))
    ap.add_argument("--only", choices=("e5", "e6"))
    ap.add_argument("--resume", action="store_true")
    a = ap.parse_args()
    R.OUT = pathlib.Path(a.out)
    R.OUT.mkdir(parents=True, exist_ok=True)
    (R.OUT / "stop").unlink(missing_ok=True)
    if a.resume:
        R.load_done()
        import csv
        R.DONE["e6_failures"] = {(r["scenario"], r["rep"]) for f in R.OUT.glob("e6_*.csv")
                                 for r in csv.DictReader(f.open())}
        random.seed(R.SEED + int(time.time()))
    else:
        random.seed(R.SEED + 5)
    R.meta("extra", PLAN, f"meta-{time.strftime('%Y%m%d-%H%M')}.json")
    R.log(f"results -> {R.OUT}")
    sampler = subprocess.Popen([sys.executable, R.ROOT / "bench/sampler.py", R.OUT, "15"],
                               stdout=open(R.OUT / "sampler.log", "a"), stderr=subprocess.STDOUT)
    try:
        if a.only in (None, "e6"):
            # push side
            R.docker("start", "jenkins")
            R.minikube("start", PUSH)
            R.safe(lambda plan: f_ci_down(plan), PLAN)
            # pull side
            R.minikube("start", PULL)
            R.minikube("stop", PUSH)
            R.docker("stop", "jenkins")
            R.wait_argocd()
            R.safe(f_argo_component, PLAN, "controller-down", "sts", "argocd-application-controller",
                   PLAN["ctrl_down_wait"])
            R.safe(f_argo_component, PLAN, "webhook-lost", "deploy", "argocd-server", 15)
            R.safe(f_git_down, PLAN, False)
            R.safe(f_git_down, PLAN, True)
        if a.only in (None, "e5"):
            R.minikube("start", PULL)
            R.minikube("stop", PUSH)
            R.docker("stop", "jenkins")
            R.wait_argocd()
            for t in INTERVALS:
                R.safe(e5_interval, PLAN, t)
        R.phase("done")
        R.log("ALL DONE")
    finally:
        (R.OUT / "stop").touch()
        sampler.wait(timeout=60)
        subprocess.run(["docker", "start", "gitea"], capture_output=True)
        try:
            set_poll(BASE_T, BASE_J)      # back to the main-run configuration
        except Exception as e:
            R.log(f"WARN restore poll interval failed: {e}")
        for prof in (PUSH, PULL):
            R.sh("minikube", "start", "-p", prof, check=False, timeout=600)
        R.sh("docker", "start", "jenkins", check=False)
        R.webhook("off")


if __name__ == "__main__":
    main()
