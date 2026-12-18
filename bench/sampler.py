#!/usr/bin/env python3
"""Resource sampler for the push/pull GitOps stand.

Every INTERVAL seconds writes long-format rows (ts, phase, source, component, metric, value):
  docker      container CPU % and memory MiB (minikube nodes, jenkins, gitea)
  k8s-top     metrics-server CPU millicores / memory MiB of Argo CD pods and control plane
  apiserver   cumulative apiserver_request_total, total and per verb (counter, diff it)
  argocd      cumulative Argo CD counters: git requests, k8s requests, reconciles (counter)

Runs until <outdir>/stop exists. Current phase label is read from <outdir>/phase.txt.
Usage: sampler.py <outdir> [interval_s]
"""
import csv, json, pathlib, re, subprocess, sys, time

OUT = pathlib.Path(sys.argv[1])
INTERVAL = float(sys.argv[2]) if len(sys.argv) > 2 else 15.0
CONTAINERS = ("gitops-push", "gitops-pull", "jenkins", "gitea")
UNITS = {"B": 1 / 2**20, "KiB": 1 / 1024, "kB": 1 / 1024, "MiB": 1, "MB": 1, "GiB": 1024, "GB": 1024}


def run(*args, timeout=20):
    try:
        r = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
        return r.stdout if r.returncode == 0 else None
    except subprocess.TimeoutExpired:
        return None


def mib(s):
    m = re.match(r"([\d.]+)\s*([A-Za-z]+)", s.strip())
    return float(m.group(1)) * UNITS.get(m.group(2), 1) if m else None


def running(name):
    return (run("docker", "inspect", "-f", "{{.State.Running}}", name) or "").strip() == "true"


def component(pod):
    # argocd-repo-server-6944dc8fbb-gwjnl -> argocd-repo-server ; argocd-application-controller-0 -> ...controller
    # kube-apiserver-gitops-pull -> kube-apiserver
    pod = re.sub(r"-[a-z0-9]{8,10}-[a-z0-9]{5}$", "", pod)
    pod = re.sub(r"-\d+$", "", pod)
    return re.sub(r"-gitops-(push|pull)$", "", pod)


def prom_sum(text, name, by=None):
    """Sum a Prometheus counter; optionally also split by one label."""
    total, split = 0.0, {}
    for line in text.splitlines():
        if not line.startswith(name + "{") and not line.startswith(name + " "):
            continue
        val = float(line.rsplit(" ", 1)[1])
        total += val
        if by:
            m = re.search(by + r'="([^"]*)"', line)
            if m:
                split[m.group(1)] = split.get(m.group(1), 0.0) + val
    return total, split


_prev_cpu = None


def host_metrics(add):
    """Whole-machine background load: proves (or not) that other programs did not disturb a measurement."""
    global _prev_cpu
    with open("/proc/stat") as f:
        v = [int(x) for x in f.readline().split()[1:]]
    idle, total = v[3] + v[4], sum(v[:8])
    if _prev_cpu:
        d_total, d_idle = total - _prev_cpu[1], idle - _prev_cpu[0]
        if d_total > 0:
            add("host", "host", "cpu_busy_pct", round(100 * (1 - d_idle / d_total), 2))
    _prev_cpu = (idle, total)
    with open("/proc/loadavg") as f:
        add("host", "host", "load1", float(f.read().split()[0]))
    mem = {}
    with open("/proc/meminfo") as f:
        for line in f:
            k, val = line.split(":")
            mem[k] = int(val.split()[0])
    add("host", "host", "mem_available_mib", round(mem["MemAvailable"] / 1024))
    add("host", "host", "swap_used_mib", round((mem["SwapTotal"] - mem["SwapFree"]) / 1024))


def sample(rows, ts, phase):
    add = lambda src, comp, metric, val: rows.append((f"{ts:.3f}", phase, src, comp, metric, val))
    host_metrics(add)

    out = run("docker", "stats", "--no-stream", "--format", "{{json .}}", *[c for c in CONTAINERS if running(c)])
    for line in (out or "").splitlines():
        d = json.loads(line)
        add("docker", d["Name"], "cpu_pct", float(d["CPUPerc"].rstrip("%")))
        add("docker", d["Name"], "mem_mib", round(mib(d["MemUsage"].split("/")[0]), 1))

    for ctx in ("gitops-push", "gitops-pull"):
        if not running(ctx):
            continue
        k = ("kubectl", "--context", ctx)
        for ns in ("argocd", "kube-system"):
            for line in (run(*k, "top", "pod", "-n", ns, "--no-headers") or "").splitlines():
                name, cpu, mem = line.split()[:3]
                comp = component(name)
                if ns == "kube-system" and comp not in ("kube-apiserver", "etcd", "kube-controller-manager"):
                    continue
                add(f"k8s-top:{ctx}", comp, "cpu_m", int(cpu.rstrip("m")))
                add(f"k8s-top:{ctx}", comp, "mem_mib", int(mem.rstrip("Mi")))

        m = run(*k, "get", "--raw", "/metrics")
        if m:
            total, verbs = prom_sum(m, "apiserver_request_total", by="verb")
            add(f"apiserver:{ctx}", "kube-apiserver", "requests_total", total)
            for verb, v in verbs.items():
                add(f"apiserver:{ctx}", "kube-apiserver", f"requests_{verb}", v)

        if ctx == "gitops-pull":
            pods = run(*k, "-n", "argocd", "get", "pods", "-o", "json")
            for p in json.loads(pods)["items"] if pods else []:
                name = p["metadata"]["name"]
                if p["status"].get("phase") != "Running":
                    continue
                for comp, port, metrics in (
                    ("argocd-repo-server", 8084, ("argocd_git_request_total",)),
                    ("argocd-application-controller", 8082,
                     ("argocd_app_k8s_request_total", "argocd_app_reconcile_count", "argocd_app_sync_total")),
                ):
                    if component(name) != comp:
                        continue
                    text = run(*k, "get", "--raw", f"/api/v1/namespaces/argocd/pods/{name}:{port}/proxy/metrics")
                    for metric in metrics:
                        if text:
                            total, split = prom_sum(text, metric, by="request_type" if "git" in metric else None)
                            add("argocd", comp, metric, total)
                            for rt, v in split.items():
                                add("argocd", comp, f"{metric}:{rt}", v)


def main():
    path = OUT / "resources.csv"
    new = not path.exists()
    with path.open("a", newline="") as f:
        w = csv.writer(f)
        if new:
            w.writerow(("ts", "phase", "source", "component", "metric", "value"))
        while not (OUT / "stop").exists():
            t = time.time()
            phase = (OUT / "phase.txt").read_text().strip() if (OUT / "phase.txt").exists() else "unknown"
            rows = []
            try:
                sample(rows, t, phase)
            except Exception as e:  # never kill a long run because of one bad sample
                rows.append((f"{t:.3f}", phase, "sampler", "error", type(e).__name__, str(e)[:200]))
            w.writerows(rows)
            f.flush()
            time.sleep(max(0.0, INTERVAL - (time.time() - t)))


if __name__ == "__main__":
    main()
