#!/usr/bin/env python3
"""Experiment runner: push (Jenkins) vs pull (Argo CD polling) vs hybrid (Argo CD + webhook).

Experiments
  E1 deploy   commit (image tag 6.16.0 <-> 6.17.0) -> all N apps rolled out and Ready
  E2 drift    manual kubectl change in the cluster -> desired state restored
  E3 idle     resource overhead with no changes (sampler only)
  E4 rollback broken release (readiness probe fails) -> git revert -> all N apps Ready again

Phases run sequentially with only the cluster under test started, to avoid interference.
Usage: run.py pilot|full [--only push|pull] [--out DIR]
"""
import argparse, csv, datetime, json, os, pathlib, platform, random, re, subprocess, sys, time
import base64, urllib.request

ROOT = pathlib.Path.home() / "gitops-thesis"
os.environ["PATH"] = f"{pathlib.Path.home()}/.local/bin:" + os.environ["PATH"]
LABEL = "app.kubernetes.io/part-of=gitops-thesis"
IMAGE = "ghcr.io/stefanprodan/podinfo"
TAGS = ("6.16.0", "6.17.0")
GOOD_PROBE, BAD_PROBE = "/readyz", "/broken-release"
POLL = 0.5          # state polling interval, s
TIMEOUT = 600       # per measurement, s
SEED = 20261119

VARIANTS = {
    "push":   dict(ctx="gitops-push", repo=ROOT / "work/apps-push", webhook=None),
    "hybrid": dict(ctx="gitops-pull", repo=ROOT / "work/apps-pull", webhook="on"),
    "poll":   dict(ctx="gitops-pull", repo=ROOT / "work/apps-pull", webhook="off"),
}

PLANS = {
    # reps per point, N values for E1, N for E2/E4, idle seconds, settle seconds,
    # random pre-commit delay for the polling variant (samples the whole poll cycle)
    "pilot": dict(e1_reps=2, e1_n=(1, 10), e24_n=10, e2_reps_pull=2, e2_reps_push=1,
                  e4_reps=2, idle=60, settle=20, cooldown=10, poll_jitter=30, push_obs=20, e2b_series=1, e2b_len=4),
    "full":  dict(e1_reps=20, e1_n=(1, 10, 50), e24_n=10, e2_reps_pull=20, e2_reps_push=5,
                  e4_reps=10, idle=600, settle=120, cooldown=15, poll_jitter=240, push_obs=60, e2b_series=2, e2b_len=7),
}

OUT: pathlib.Path
_writers = {}
DONE = {}       # --resume: table -> set of keys already in the CSVs


def load_done():
    for table, cols in (("e1_deploy", ("variant", "n_apps", "rep")),
                        ("e2_drift", ("series", "variant", "drift", "rep")),
                        ("e4_rollback", ("variant", "rep"))):
        f = OUT / f"{table}.csv"
        DONE[table] = set()
        if f.exists():
            for r in csv.DictReader(f.open()):
                DONE[table].add(tuple(str(r.get(c, "isolated" if c == "series" else "")) for c in cols))
    phases = {}
    f = OUT / "resources.csv"
    if f.exists():
        seen = set()
        for r in csv.DictReader(f.open()):
            seen.add((r["phase"], r["ts"]))
        for ph, _ in seen:
            phases[ph] = phases.get(ph, 0) + 1
    DONE["phases"] = phases


def done_already(table, *key):
    return tuple(str(k) for k in key) in DONE.get(table, set())


# ---------------------------------------------------------------- helpers
def log(msg):
    line = f"[{datetime.datetime.now():%Y-%m-%d %H:%M:%S}] {msg}"
    print(line, flush=True)


def sh(*args, check=True, timeout=300):
    r = subprocess.run([str(a) for a in args], capture_output=True, text=True, timeout=timeout)
    if check and r.returncode:
        raise RuntimeError(f"{' '.join(map(str, args))}\n{r.stderr.strip()}")
    return r


def kubectl(ctx, *args, check=True):
    return sh("kubectl", "--context", ctx, *args, check=check)


def phase(name):
    (OUT / "phase.txt").write_text(name)
    log(f"--- phase {name}")


def write(table, row):
    if table not in _writers:
        path = OUT / f"{table}.csv"
        f = path.open("a", newline="")
        w = csv.DictWriter(f, fieldnames=list(row))
        if path.stat().st_size == 0:
            w.writeheader()
        _writers[table] = (f, w)
    f, w = _writers[table]
    w.writerow({k: (round(v, 3) if isinstance(v, float) else v) for k, v in row.items()})
    f.flush()


def secret(name):
    return (ROOT / ".secrets" / name).read_text().strip()


def other(tag):
    return TAGS[1] if tag == TAGS[0] else TAGS[0]


def iso(ts):
    return datetime.datetime.fromtimestamp(ts).isoformat(timespec="milliseconds")


# ---------------------------------------------------------------- cluster state
def deployments(ctx):
    r = kubectl(ctx, "get", "deploy", "-A", "-l", LABEL, "-o", "json", check=False)
    if r.returncode:
        return None
    out = {}
    for d in json.loads(r.stdout)["items"]:
        c = d["spec"]["template"]["spec"]["containers"][0]
        st = d.get("status", {})
        out[d["metadata"]["namespace"]] = dict(
            tag=c["image"].rsplit(":", 1)[1],
            probe=c.get("readinessProbe", {}).get("httpGet", {}).get("path"),
            replicas=d["spec"].get("replicas", 1),
            gen=d["metadata"]["generation"], obs=st.get("observedGeneration", 0),
            upd=st.get("updatedReplicas", 0), ready=st.get("readyReplicas", 0),
            avail=st.get("availableReplicas", 0), total=st.get("replicas", 0),
            unavail=st.get("unavailableReplicas", 0))
    return out


def want_ns(n):
    return [f"app-{i:02d}" for i in range(1, n + 1)]


def spec_ok(d, tag, probe):
    return d["replicas"] == 1 and (tag is None or d["tag"] == tag) and (probe is None or d["probe"] == probe)


def done(d, tag, probe):
    """Rollout finished: spec matches, controller observed it, exactly 1 pod, updated, ready, available."""
    return (spec_ok(d, tag, probe) and d["obs"] >= d["gen"] and d["upd"] == 1 and d["ready"] == 1
            and d["avail"] == 1 and d["total"] == 1 and d["unavail"] == 0)


def wait_state(ctx, n, tag, probe, t0, timeout=TIMEOUT):
    """Poll until all N apps are rolled out to (tag, probe).
    Returns seconds since t0 for: first app spec changed, all specs changed, all Ready."""
    names = want_ns(n)
    first = all_spec = None
    polls = 0
    while True:
        t = time.time()
        st = deployments(ctx) or {}
        polls += 1
        ok = [ns for ns in names if ns in st and spec_ok(st[ns], tag, probe)]
        if ok and first is None:
            first = t - t0
        if len(ok) == n and all_spec is None:
            all_spec = t - t0
        if all(ns in st and done(st[ns], tag, probe) for ns in names):
            return dict(first_applied_s=first, all_applied_s=all_spec, ready_s=t - t0, timeout=False, polls=polls)
        if t - t0 > timeout:
            return dict(first_applied_s=first, all_applied_s=all_spec, ready_s=None, timeout=True, polls=polls)
        time.sleep(POLL)


# ---------------------------------------------------------------- git
def git(repo, *args):
    return sh("git", "-C", repo, *args)


def repo_tag(repo):
    return re.search(r"newTag: (\S+)", (repo / "base/kustomization.yaml").read_text()).group(1)


def repo_probe(repo):
    return GOOD_PROBE if f"path: {GOOD_PROBE}" in (repo / "base/deployment.yaml").read_text() else BAD_PROBE


def repo_scale(repo):
    return len(list((repo / "envs").iterdir()))


def set_tag(repo, tag):
    p = repo / "base/kustomization.yaml"
    p.write_text(re.sub(r"newTag: \S+", f"newTag: {tag}", p.read_text()))


def set_probe(repo, probe):
    p = repo / "base/deployment.yaml"
    p.write_text(re.sub(r"path: (/readyz|/broken-release)", f"path: {probe}", p.read_text()))


def commit(repo, msg):
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "--allow-empty", "-m", msg)
    return git(repo, "rev-parse", "HEAD").stdout.strip()


def push(repo):
    """Returns (t0, push_duration). t0 = the moment the change leaves the developer."""
    t0 = time.time()
    git(repo, "push", "-q", "origin", "main")
    return t0, time.time() - t0


# ---------------------------------------------------------------- tools
def webhook(state):
    if state:
        sh(ROOT / "scripts/argocd-webhook.sh", state)
        log(f"argocd webhook -> {state}")


def argo_refresh():
    kubectl("gitops-pull", "-n", "argocd", "annotate", "application", "apps-pull",
            "argocd.argoproj.io/refresh=normal", "--overwrite")


def jenkins_api(path):
    req = urllib.request.Request(f"http://127.0.0.1:8081{path}")
    tok = base64.b64encode(f"admin:{secret('jenkins-admin-password')}".encode()).decode()
    req.add_header("Authorization", f"Basic {tok}")
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.load(r)


def jenkins_build(sha, wait=90):
    q = ("/job/deploy-push/api/json?tree=builds[number,timestamp,duration,result,building,"
         "actions[lastBuiltRevision[SHA1]]]{0,15}")
    end = time.time() + wait
    while time.time() < end:
        for b in jenkins_api(q)["builds"]:
            shas = [a["lastBuiltRevision"]["SHA1"] for a in b["actions"] if a and a.get("lastBuiltRevision")]
            if sha in shas and not b["building"]:
                return dict(build=b["number"], start=b["timestamp"] / 1000,
                            end=(b["timestamp"] + b["duration"]) / 1000, result=b["result"])
        time.sleep(1)
    return {}


def argo_operation(sha):
    app = json.loads(kubectl("gitops-pull", "-n", "argocd", "get", "application", "apps-pull", "-o", "json").stdout)
    op = app.get("status", {}).get("operationState", {})
    if op.get("syncResult", {}).get("revision") != sha:
        return {}
    ts = lambda s: datetime.datetime.fromisoformat(s).timestamp() if s else None
    return dict(start=ts(op.get("startedAt")), end=ts(op.get("finishedAt")), result=op.get("phase"))


def tool_times(variant, sha, t0):
    t = jenkins_build(sha) if variant == "push" else argo_operation(sha)
    rel = lambda k: (t[k] - t0) if t.get(k) else None
    return dict(tool_start_s=rel("start"), tool_end_s=rel("end"), tool_result=t.get("result"),
                tool_build=t.get("build"))


# ---------------------------------------------------------------- setup / convergence (not measured)
def converge(variant, n):
    """Bring repo + cluster to N apps, current tag, good probe, everything Ready."""
    cfg = VARIANTS[variant]
    ctx, repo = cfg["ctx"], cfg["repo"]
    changed = False
    if repo_scale(repo) != n:
        sh(ROOT / "scripts/set-scale.sh", repo, n)
        changed = True
    if repo_probe(repo) != GOOD_PROBE:
        set_probe(repo, GOOD_PROBE)
        changed = True
    if changed or git(repo, "status", "--porcelain").stdout.strip():
        commit(repo, f"setup: {variant} n={n}")
    git(repo, "push", "-q", "origin", "main")
    if ctx == "gitops-pull":
        argo_refresh()
    else:
        # push model has no prune: remove apps above N by hand (setup step, not measured)
        extra = [ns for ns in (deployments(ctx) or {}) if ns not in want_ns(n)]
        if extra:
            kubectl(ctx, "delete", "ns", *extra, "--wait=true")
        st = deployments(ctx) or {}
        if not changed and not all(ns in st and done(st[ns], repo_tag(repo), GOOD_PROBE) for ns in want_ns(n)):
            commit(repo, f"setup: trigger {variant} n={n}")   # Jenkins runs only on a push event
            git(repo, "push", "-q", "origin", "main")
    res = wait_state(ctx, n, repo_tag(repo), GOOD_PROBE, time.time(), timeout=900)
    if res["timeout"]:
        raise RuntimeError(f"converge {variant} n={n} timed out")
    # wait until extra apps and their namespaces are gone (Argo CD prune is asynchronous)
    for _ in range(300):
        ns = kubectl(ctx, "get", "ns", "-l", LABEL, "-o", "name").stdout.split()
        if len(ns) == n and set(deployments(ctx) or {}) <= set(want_ns(n)):
            break
        time.sleep(1)
    time.sleep(5)


def cooldown(plan, variant):
    d = plan["cooldown"] + (random.uniform(0, plan["poll_jitter"]) if variant == "poll" else 0.0)
    time.sleep(d)
    return d


# ---------------------------------------------------------------- experiments
def e1_deploy(plan, variant):
    cfg = VARIANTS[variant]
    ctx, repo = cfg["ctx"], cfg["repo"]
    webhook(cfg["webhook"])
    for n in plan["e1_n"]:
        todo = [r for r in range(1, plan["e1_reps"] + 1) if not done_already("e1_deploy", variant, n, r)]
        if not todo:
            log(f"skip E1 {variant} n={n}: already measured")
            continue
        phase(f"e1-{variant}-n{n}-setup")
        converge(variant, n)
        phase(f"e1-{variant}-n{n}")
        for rep in todo:
            delay = cooldown(plan, variant)
            cur = repo_tag(repo)
            new = other(cur)
            set_tag(repo, new)
            sha = commit(repo, f"e1 {variant} n={n} rep={rep}: {cur} -> {new}")
            t0, push_s = push(repo)
            res = wait_state(ctx, n, new, GOOD_PROBE, t0)
            row = dict(experiment="E1", variant=variant, n_apps=n, rep=rep, commit=sha[:10],
                       t0=iso(t0), pre_delay_s=delay, push_s=push_s, **tool_times(variant, sha, t0), **res)
            write("e1_deploy", row)
            log(f"E1 {variant:6} n={n:<2} rep={rep:<2} ready={res['ready_s'] and round(res['ready_s'], 1)}s")
            if res["timeout"]:
                converge(variant, n)


def apply_drift(ctx, kind, ns, tag):
    if kind == "scale":
        kubectl(ctx, "-n", ns, "scale", "deploy", "podinfo", "--replicas=3")
    elif kind == "image":
        kubectl(ctx, "-n", ns, "set", "image", "deploy/podinfo", f"podinfo={IMAGE}:{other(tag)}")
    elif kind == "delete":
        kubectl(ctx, "-n", ns, "delete", "deploy", "podinfo", "--wait=false")


def wait_one(ctx, ns, tag, t0, timeout):
    """Seconds until one app's spec is restored and until it is Ready again."""
    spec_t = None
    while time.time() - t0 < timeout:
        d = (deployments(ctx) or {}).get(ns)
        t = time.time()
        if d and spec_ok(d, tag, GOOD_PROBE) and spec_t is None:
            spec_t = t - t0
        if d and done(d, tag, GOOD_PROBE):
            return spec_t, t - t0
        time.sleep(POLL / 2)
    return spec_t, None


def autoheal_count():
    app = json.loads(kubectl("gitops-pull", "-n", "argocd", "get", "application", "apps-pull", "-o", "json").stdout)
    op = app.get("status", {}).get("operationState", {}).get("operation", {}).get("sync", {})
    return op.get("autoHealAttemptsCount", 0)


MARKER = """apiVersion: v1
kind: ConfigMap
metadata:
  name: gitops-thesis-marker
  namespace: app-01
data:
  rev: "{rev}"
"""


def reset_autoheal(repo):
    """A real change in Git (marker ConfigMap, no pod impact) makes Argo CD run a regular auto-sync,
    which sets autoHealAttemptsCount back to 0. An empty commit does NOT: the app stays Synced, no sync runs."""
    (repo / "marker.yaml").write_text(MARKER.format(rev=f"{time.time():.3f}"))
    if "marker.yaml" not in (repo / "kustomization.yaml").read_text():
        with (repo / "kustomization.yaml").open("a") as f:
            f.write("  - marker.yaml\n")
    sha = commit(repo, "e2: marker change (resets self-heal backoff)")
    push(repo)
    argo_refresh()
    for _ in range(240):
        app = json.loads(kubectl("gitops-pull", "-n", "argocd", "get", "application", "apps-pull", "-o", "json").stdout)
        op = app.get("status", {}).get("operationState", {})
        if op.get("syncResult", {}).get("revision") == sha and op.get("phase") == "Succeeded":
            break
        time.sleep(0.5)
    else:
        log("WARN reset_autoheal: sync for marker commit not observed")
    time.sleep(2)
    return autoheal_count()


def e2_drift(plan, variant):
    """push: observe window, then next pipeline run.
    pull: E2a isolated drift (self-heal backoff reset before each drift) and
          E2b repeated drift series (shows the exponential self-heal backoff)."""
    cfg = VARIANTS[variant]
    ctx, repo = cfg["ctx"], cfg["repo"]
    n = plan["e24_n"]
    label = "pull" if variant != "push" else "push"
    phase(f"e2-{label}-setup")
    converge(variant, n)
    phase(f"e2-{label}")
    reps = plan["e2_reps_push"] if variant == "push" else plan["e2_reps_pull"]
    for kind in ("scale", "image", "delete"):
        for rep in range(1, reps + 1):
            if done_already("e2_drift", "isolated", label, kind, rep):
                continue
            time.sleep(plan["cooldown"])
            attempts = reset_autoheal(repo) if variant != "push" else None
            ns = random.choice(want_ns(n))
            tag = repo_tag(repo)
            t0 = time.time()
            apply_drift(ctx, kind, ns, tag)
            row = dict(experiment="E2", series="isolated", variant=label, n_apps=n, drift=kind, rep=rep,
                       namespace=ns, t0=iso(t0), autoheal_attempts_before=attempts)
            if variant == "push":
                time.sleep(plan["push_obs"])
                d = (deployments(ctx) or {}).get(ns)
                row["restored_without_trigger"] = bool(d and done(d, tag, GOOD_PROBE))
                row["observed_s"] = time.time() - t0
                commit(repo, f"e2 push {kind} rep={rep}: re-run pipeline")
                t1, _ = push(repo)
                spec_s, ready_s = wait_one(ctx, ns, tag, t1, TIMEOUT)
                row.update(trigger="next pipeline run", spec_restored_s=spec_s, ready_s=ready_s)
            else:
                spec_s, ready_s = wait_one(ctx, ns, tag, t0, 400)
                row.update(restored_without_trigger=spec_s is not None, observed_s=None,
                           trigger="selfHeal", spec_restored_s=spec_s, ready_s=ready_s)
            write("e2_drift", row)
            log(f"E2 {label:4} {kind:6} rep={rep:<2} attempts={attempts} "
                f"spec={row['spec_restored_s'] and round(row['spec_restored_s'], 1)}s")
            wait_state(ctx, n, tag, GOOD_PROBE, time.time(), timeout=300)

    if variant == "push":
        return
    phase("e2b-pull-repeated")
    for series in range(1, plan["e2b_series"] + 1):
        if done_already("e2_drift", f"repeated-{series}", label, "scale", plan["e2b_len"]):
            continue
        time.sleep(plan["cooldown"])
        reset_autoheal(repo)
        for k in range(1, plan["e2b_len"] + 1):
            ns = random.choice(want_ns(n))
            tag = repo_tag(repo)
            attempts = autoheal_count()
            t0 = time.time()
            apply_drift(ctx, "scale", ns, tag)
            spec_s, ready_s = wait_one(ctx, ns, tag, t0, 400)
            write("e2_drift", dict(experiment="E2", series=f"repeated-{series}", variant=label, n_apps=n,
                                   drift="scale", rep=k, namespace=ns, t0=iso(t0),
                                   autoheal_attempts_before=attempts, restored_without_trigger=spec_s is not None,
                                   observed_s=None, trigger="selfHeal", spec_restored_s=spec_s, ready_s=ready_s))
            log(f"E2b series={series} drift#{k} attempts={attempts} spec={spec_s and round(spec_s, 1)}s")
            wait_state(ctx, n, tag, GOOD_PROBE, time.time(), timeout=300)
            time.sleep(5)


def e4_rollback(plan, variant):
    cfg = VARIANTS[variant]
    ctx, repo = cfg["ctx"], cfg["repo"]
    n = plan["e24_n"]
    webhook(cfg["webhook"])
    todo = [r for r in range(1, plan["e4_reps"] + 1) if not done_already("e4_rollback", variant, r)]
    if not todo:
        log(f"skip E4 {variant}: already measured")
        return
    phase(f"e4-{variant}-setup")
    converge(variant, n)
    phase(f"e4-{variant}")
    for rep in todo:
        delay1 = cooldown(plan, variant)
        tag = repo_tag(repo)
        set_probe(repo, BAD_PROBE)
        bad_sha = commit(repo, f"e4 {variant} rep={rep}: broken release (readiness never passes)")
        tb, _ = push(repo)
        bad = wait_bad(ctx, n, tb)
        delay2 = cooldown(plan, variant)       # time until the operator reacts
        git(repo, "revert", "--no-edit", "HEAD")
        sha = git(repo, "rev-parse", "HEAD").stdout.strip()
        t0, push_s = push(repo)
        res = wait_state(ctx, n, tag, GOOD_PROBE, t0)
        row = dict(experiment="E4", variant=variant, n_apps=n, rep=rep, bad_commit=bad_sha[:10],
                   revert_commit=sha[:10], t0=iso(t0), bad_applied_s=bad, pre_delay_s=delay1,
                   react_delay_s=delay2, push_s=push_s, **tool_times(variant, sha, t0), **res)
        write("e4_rollback", row)
        log(f"E4 {variant:6} rep={rep:<2} bad_applied={bad and round(bad, 1)}s rollback_ready={res['ready_s'] and round(res['ready_s'], 1)}s")
        if res["timeout"]:
            converge(variant, n)


def wait_bad(ctx, n, t0):
    """Seconds until the broken release spec reached all N apps and new pods exist."""
    names = want_ns(n)
    while time.time() - t0 < TIMEOUT:
        st = deployments(ctx) or {}
        if all(ns in st and st[ns]["probe"] == BAD_PROBE and st[ns]["obs"] >= st[ns]["gen"] and st[ns]["upd"] == 1
               for ns in names):
            return time.time() - t0
        time.sleep(POLL)
    return None


def e3_idle(plan, label):
    if DONE.get("phases", {}).get(f"e3-idle-{label}", 0) >= plan["idle"] / 15 * 0.8:
        log(f"skip E3 idle {label}: already measured")
        return
    phase(f"e3-idle-{label}")
    time.sleep(plan["idle"])


# ---------------------------------------------------------------- phases
def minikube(action, profile):
    log(f"minikube {action} {profile}")
    sh("minikube", action, "-p", profile, timeout=600)


def docker(action, name):
    log(f"docker {action} {name}")
    sh("docker", action, name)


def wait_argocd():
    for _ in range(120):
        r = kubectl("gitops-pull", "-n", "argocd", "get", "pods", "--no-headers", check=False)
        lines = [l for l in r.stdout.splitlines() if "Completed" not in l]
        if lines and all(l.split()[1].split("/")[0] == l.split()[1].split("/")[1] for l in lines):
            return
        time.sleep(5)
    raise RuntimeError("argocd not ready")


def safe(fn, *args):
    """One failed experiment must not kill a many-hour run: log it and continue."""
    import traceback
    try:
        fn(*args)
    except Exception:
        log(f"ERROR in {fn.__name__}{args[1:]}: experiment skipped\n{traceback.format_exc()}")
        (OUT / "errors.log").open("a").write(f"{datetime.datetime.now()} {fn.__name__}{args[1:]}\n{traceback.format_exc()}\n")


def phase_push(plan):
    docker("start", "jenkins")
    minikube("start", "gitops-push")
    minikube("stop", "gitops-pull")
    for _ in range(60):  # Jenkins up?
        try:
            jenkins_api("/api/json?tree=mode")
            break
        except Exception:
            time.sleep(5)
    phase("settle-push")
    time.sleep(plan["settle"])
    safe(e3_idle, plan, "push")
    safe(e1_deploy, plan, "push")
    safe(e2_drift, plan, "push")
    safe(e4_rollback, plan, "push")


def phase_pull(plan):
    minikube("start", "gitops-pull")
    minikube("stop", "gitops-push")
    docker("stop", "jenkins")
    wait_argocd()
    webhook("off")
    phase("settle-pull")
    time.sleep(plan["settle"])
    safe(e3_idle, plan, "pull")
    safe(e1_deploy, plan, "hybrid")
    safe(e1_deploy, plan, "poll")
    safe(e2_drift, plan, "poll")
    safe(e4_rollback, plan, "hybrid")
    safe(e4_rollback, plan, "poll")


def meta(plan_name, plan, fname="meta.json"):
    def out(*a):
        r = sh(*a, check=False)
        return (r.stdout or r.stderr).strip()
    argocm = json.loads(out("kubectl", "--context", "gitops-pull", "-n", "argocd", "get", "cm", "argocd-cm", "-o", "json") or "{}")
    data = dict(
        started=datetime.datetime.now().isoformat(), plan=plan_name, params=plan, seed=SEED,
        poll_interval_s=POLL, timeout_s=TIMEOUT,
        host=dict(cpus=os.cpu_count(), kernel=platform.release(),
                  mem=out("sh", "-c", "free -g | awk '/Mem/{print $2\" GiB\"}'")),
        versions=dict(
            minikube=out("minikube", "version", "--short"),
            kubectl=out("kubectl", "version", "--client", "-o", "json"),
            helm=out("helm", "version", "--short"),
            docker=out("docker", "version", "--format", "{{.Server.Version}}"),
            argocd_chart=out("helm", "--kube-context", "gitops-pull", "-n", "argocd", "list", "-o", "json"),
            gitea=out("curl", "-s", "http://127.0.0.1:3000/api/v1/version"),
            stand_commit=out("git", "-C", ROOT, "rev-parse", "HEAD"),
            bench_sha256=out("sh", "-c", f"cd {ROOT} && sha256sum bench/run.py bench/sampler.py scripts/set-scale.sh"),
        ),
        argocd_cm={k: v for k, v in argocm.get("data", {}).items() if k.startswith("timeout")},
        minikube_profiles=out("minikube", "profile", "list", "-o", "json"),
    )
    try:
        data["versions"]["jenkins_plugins"] = {
            p["shortName"]: p["version"] for p in jenkins_api("/pluginManager/api/json?depth=1")["plugins"]}
    except Exception as e:
        data["versions"]["jenkins_plugins"] = f"unavailable: {e}"
    (OUT / fname).write_text(json.dumps(data, indent=2, ensure_ascii=False))


def main():
    global OUT
    ap = argparse.ArgumentParser()
    ap.add_argument("plan", choices=PLANS)
    ap.add_argument("--only", choices=("push", "pull"))
    ap.add_argument("--out")
    ap.add_argument("--resume", action="store_true", help="continue a stopped run in --out, skipping finished measurements")
    a = ap.parse_args()
    plan = PLANS[a.plan]
    OUT = pathlib.Path(a.out) if a.out else ROOT / "results" / f"{datetime.datetime.now():%Y%m%d-%H%M}-{a.plan}"
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "stop").unlink(missing_ok=True)
    if a.resume:
        load_done()
        random.seed(SEED + int(time.time()))   # do not replay the same delays
        stamp = f"{datetime.datetime.now():%Y%m%d-%H%M}"
        meta(a.plan, plan, f"meta-resume-{stamp}.json")   # original meta.json stays untouched
        log(f"resume: " + ", ".join(f"{k}={len(v)}" for k, v in DONE.items()))
    else:
        random.seed(SEED)
        meta(a.plan, plan)
    log(f"results -> {OUT}")
    sampler = subprocess.Popen([sys.executable, ROOT / "bench/sampler.py", OUT, "15"],
                               stdout=open(OUT / "sampler.log", "a"), stderr=subprocess.STDOUT)
    try:
        if a.only in (None, "push"):
            phase_push(plan)
        if a.only in (None, "pull"):
            phase_pull(plan)
        phase("done")
        log("ALL DONE")
    finally:
        (OUT / "stop").touch()
        sampler.wait(timeout=60)
        # leave the whole stand running again
        for p in ("gitops-push", "gitops-pull"):
            sh("minikube", "start", "-p", p, check=False, timeout=600)
        sh("docker", "start", "jenkins", check=False)
        webhook("off")


if __name__ == "__main__":
    main()
