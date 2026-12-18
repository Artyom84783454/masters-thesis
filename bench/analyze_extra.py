#!/usr/bin/env python3
"""Report for the supplementary experiments (bench/extra.py).

Usage: .venv/bin/python bench/analyze_extra.py results/extra results/full
Writes results/extra/report/: summary.md, tables/*.csv, figures/*.png (300 dpi)
E5 compares T = 30/60 s with the main run's T = 120 s (results/full, poll and hybrid, N = 10).
"""
import pathlib, sys
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from scipy import stats

EXTRA, FULL = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2])
REP = EXTRA / "report"
FIG, TAB = REP / "figures", REP / "tables"
for d in (FIG, TAB):
    d.mkdir(parents=True, exist_ok=True)
rng = np.random.default_rng(20261122)
N = 10

from plotstyle import COLOR, GRID, INK, INK2, T_COLOR, apply as apply_style  # спільний стиль рисунків записки
apply_style()

md = []
def h(text, level=2): md.extend(["", "#" * level + " " + text, ""])
def p(text=""): md.append(text)


def table(df, name, caption):
    df.to_csv(TAB / f"{name}.csv", index=False)
    show = df.copy()
    for c in show.columns:
        if c.endswith("_p") or c == "p_value":
            show[c] = show[c].map(lambda v: "" if pd.isna(v) else f"{v:.2e}")
        elif any(k in c for k in ("rho", "delta")):
            show[c] = show[c].map(lambda v: "" if pd.isna(v) else f"{v:.3f}")
        elif pd.api.types.is_float_dtype(show[c]):
            show[c] = show[c].map(lambda v: "" if pd.isna(v) else f"{v:.1f}")
    p(f"**{caption}** (`tables/{name}.csv`)")
    p()
    p(show.to_markdown(index=False, disable_numparse=True))
    p()


def savefig(fig, name, caption):
    fig.tight_layout()
    fig.savefig(FIG / f"{name}.png", bbox_inches="tight")
    plt.close(fig)
    p(f"![{caption}](figures/{name}.png)")
    p(f"*{caption}*")
    p()


def boot_ci(x, b=5000):
    x = np.asarray(x, float)
    if len(x) < 3:
        return (np.nan, np.nan)
    s = [np.median(rng.choice(x, len(x))) for _ in range(b)]
    return tuple(np.percentile(s, [2.5, 97.5]))


def cliffs_delta(a, b):
    a, b = np.asarray(a), np.asarray(b)
    return ((a[:, None] > b[None, :]).sum() - (a[:, None] < b[None, :]).sum()) / (len(a) * len(b))


def load_res(run):
    f = run / "resources.csv"
    r = pd.read_csv(f)
    r = r[r["source"] != "sampler"].copy()
    r["value"] = pd.to_numeric(r["value"], errors="coerce")
    return r


def counter_rate(d, source, metric, per=3600):
    s = d[(d.source == source) & (d.metric == metric)].sort_values("ts")
    if len(s) < 2:
        return np.nan
    dv = s["value"].diff().clip(lower=0).sum()          # tolerate a counter reset
    return dv / (s["ts"].iloc[-1] - s["ts"].iloc[0]) * per


def idle_cost(r, phase):
    d = r[r.phase == phase]
    if not len(d):
        return None
    a = d[(d.source == "k8s-top:gitops-pull") & d.component.str.startswith("argocd")]
    cpu = a[a.metric == "cpu_m"].groupby("ts")["value"].sum()
    mem = a[a.metric == "mem_mib"].groupby("ts")["value"].sum()
    ctrl = a[(a.component == "argocd-application-controller") & (a.metric == "cpu_m")]["value"]
    repo = a[(a.component == "argocd-repo-server") & (a.metric == "cpu_m")]["value"]
    return dict(samples=len(cpu), argocd_cpu_m_mean=cpu.mean(), argocd_cpu_m_p95=cpu.quantile(.95),
                controller_cpu_m=ctrl.mean(), repo_server_cpu_m=repo.mean(), argocd_mem_mib=mem.mean(),
                git_ls_remote_per_h=counter_rate(d, "argocd", "argocd_git_request_total:ls-remote"),
                git_fetch_per_h=counter_rate(d, "argocd", "argocd_git_request_total:fetch"),
                reconciles_per_h=counter_rate(d, "argocd", "argocd_app_reconcile_count"),
                api_req_per_min=counter_rate(d, "apiserver:gitops-pull", "requests_total", 60))


# ---------------------------------------------------------------- E5
def e5():
    h("E5. Інтервал опитування Argo CD: затримка проти вартості")
    p("Чистий pull, N = 10. Конфігурація T = 30 / 60 с (jitter J = T/2, те саме співвідношення, що 120/60 в основному прогоні), "
      "по 10 повторів, пауза перед комітом U(0, 2T+J). Точку T = 120 с і гібрид узято з `results/full` (N = 10, 20 повторів).")
    p()
    ex = pd.read_csv(EXTRA / "e1_deploy.csv") if (EXTRA / "e1_deploy.csv").exists() else pd.DataFrame()
    fu = pd.read_csv(FULL / "e1_deploy.csv")
    fu = fu[fu.n_apps == N]
    series = {}
    for t in (30, 60):
        if len(ex) and (ex.variant == f"poll{t}").any():
            series[t] = ex[ex.variant == f"poll{t}"]["ready_s"].dropna()
    series[120] = fu[fu.variant == "poll"]["ready_s"].dropna()
    hyb = fu[fu.variant == "hybrid"]["ready_s"].dropna()

    rf, re_ = load_res(FULL), load_res(EXTRA)
    cost = {120: idle_cost(rf, "e3-idle-pull")}
    for t in (30, 60):
        cost[t] = idle_cost(re_, f"e3-idle-pull-T{t}")

    rows = []
    for t in sorted(series):
        x = series[t]
        lo, hi = boot_ci(x)
        c = cost.get(t) or {}
        rows.append(dict(T_s=t, J_s=t // 2, bound_2TJ_s=2 * t + t // 2, n=len(x), median_s=x.median(),
                         ci95_lo=lo, ci95_hi=hi, p90_s=x.quantile(.9), max_s=x.max(),
                         share_over_bound=(x > 2 * t + t // 2).mean(),
                         git_ls_remote_per_h=c.get("git_ls_remote_per_h"),
                         argocd_cpu_m_mean=c.get("argocd_cpu_m_mean"), argocd_mem_mib=c.get("argocd_mem_mib"),
                         reconciles_per_h=c.get("reconciles_per_h"), api_req_per_min=c.get("api_req_per_min")))
    t5 = pd.DataFrame(rows)
    table(t5, "e5_interval", "Таблиця E5.1. Час commit -> Ready (с) і вартість простою за різних T")

    if len(series) >= 2:
        groups = [series[t].values for t in sorted(series)]
        kw = stats.kruskal(*groups)
        tt = np.concatenate([[t] * len(series[t]) for t in sorted(series)])
        rho = stats.spearmanr(tt, np.concatenate(groups))
        pairs = []
        for a, b in ((30, 60), (60, 120), (30, 120)):
            if a in series and b in series:
                u = stats.mannwhitneyu(series[a], series[b])
                pairs.append(dict(pair=f"T{a} vs T{b}", p_value=u.pvalue, cliffs_delta=cliffs_delta(series[a], series[b])))
        if hyb.size:
            for t in sorted(series):
                u = stats.mannwhitneyu(series[t], hyb)
                pairs.append(dict(pair=f"T{t} vs гібрид", p_value=u.pvalue, cliffs_delta=cliffs_delta(series[t], hyb)))
        table(pd.DataFrame(pairs), "e5_tests", "Таблиця E5.2. Попарні порівняння (Mann-Whitney U, Cliff's delta)")
        p(f"Kruskal-Wallis за T: H = {kw.statistic:.2f}, p = {kw.pvalue:.2e}; Spearman rho(T, час) = "
          f"{rho.statistic:.3f}, p = {rho.pvalue:.2e}. Гібрид при N = 10: медіана {hyb.median():.1f} с.")
        p()

    # figure: delay distribution per T + trade-off
    fig, (a1, a2) = plt.subplots(1, 2, figsize=(8.2, 3.8))
    ts = sorted(series)
    for i, t in enumerate(ts):
        x = series[t].values
        a1.scatter(i + rng.uniform(-.12, .12, len(x)), x, s=16, color=T_COLOR[t], alpha=.85, zorder=3)
        a1.hlines(np.median(x), i - .25, i + .25, color=INK, lw=2, zorder=4)
        a1.hlines(2 * t + t // 2, i - .35, i + .35, color=INK2, lw=1, ls="--", zorder=2)
    a1.scatter(len(ts) + rng.uniform(-.12, .12, len(hyb)), hyb, s=16, color=COLOR["hybrid"], alpha=.85, zorder=3)
    a1.hlines(hyb.median(), len(ts) - .25, len(ts) + .25, color=INK, lw=2, zorder=4)
    a1.set_xticks(range(len(ts) + 1), [f"T = {t} с" for t in ts] + ["гібрид\n(T = 120 с)"])
    a1.set_ylabel("commit → Ready, с")
    a1.set_title("Затримка доставки, N = 10", loc="left", fontsize=10)
    a1.plot([], [], color=INK, lw=2, label="медіана")
    a1.plot([], [], color=INK2, lw=1, ls="--", label="межа 2T+J")
    a1.legend(loc="upper left", fontsize=9)
    for t in ts:
        c = cost.get(t)
        if c and not np.isnan(c["git_ls_remote_per_h"]):
            a2.scatter(c["git_ls_remote_per_h"], series[t].median(), s=60, color=T_COLOR[t], zorder=3)
            a2.annotate(f"T = {t} с", (c["git_ls_remote_per_h"], series[t].median()),
                        textcoords="offset points", xytext=(8, 4), fontsize=9, color=INK)
    if cost.get(120):
        a2.scatter(cost[120]["git_ls_remote_per_h"], hyb.median(), s=60, color=COLOR["hybrid"], marker="D", zorder=3)
        a2.annotate("гібрид", (cost[120]["git_ls_remote_per_h"], hyb.median()),
                    textcoords="offset points", xytext=(8, -10), fontsize=9, color=INK)
    a2.set_xlabel("запитів ls-remote до Git за годину (простій)")
    a2.set_ylabel("медіана commit → Ready, с")
    a2.set_title("Компроміс: свіжість проти навантаження на Git", loc="left", fontsize=10)
    a2.set_ylim(bottom=0)
    a2.set_xlim(left=0)
    savefig(fig, "e5_interval", "Рис. E5.1. Вплив інтервалу опитування: розподіл затримки і компроміс із навантаженням на Git")


# ---------------------------------------------------------------- E6
SCEN = [
    ("ci_down", "Push: Jenkins недоступний у момент push", "Зміну доставлено після відновлення CI без нового коміту?"),
    ("controller_down", "Гібрид: application-controller зупинено", "Зміну застосовано після відновлення?"),
    ("webhook_lost", "Гібрид: argocd-server (приймач webhook) недоступний у момент push", "Зміну доставлено опитуванням?"),
    ("git_down_early", "Pull: Git недоступний, дрейф через 5 с", "selfHeal працює без Git?"),
    ("git_down_late", "Pull: Git недоступний, дрейф через 200 с", "selfHeal працює без Git?"),
]


def e6():
    h("E6. Відмови компонентів (N = 10, по 3 повтори)")
    rows = []
    for key, title, q in SCEN:
        f = EXTRA / f"e6_{key}.csv"
        if not f.exists():
            rows.append(dict(scenario=title, question=q, reps=0, outcome="немає даних"))
            continue
        d = pd.read_csv(f)
        if key == "ci_down":
            ok = d["delivered_after_ci_up"].astype(str).eq("True")
            out = f"доставлено {ok.sum()}/{len(d)}; втрачено {(~ok).sum()}/{len(d)} (до наступного коміту)"
            t = f"перезапуск Jenkins {d['jenkins_restart_s'].median():.1f} с"
        elif key in ("controller_down", "webhook_lost"):
            ok = d["ready_from_push_s"].notna()
            out = f"доставлено {ok.sum()}/{len(d)}; під час відмови {d['delivered_while_down'].astype(str).eq('True').sum()}/{len(d)}"
            t = (f"від push до Ready: медіана {d['ready_from_push_s'].median():.1f} с (макс. {d['ready_from_push_s'].max():.1f}); "
                 f"після відновлення {d['ready_after_restore_s'].median():.1f} с")
        else:
            healed = d["healed_while_git_down"].astype(str).eq("True")
            out = f"виправлено без Git {healed.sum()}/{len(d)}"
            parts = []
            if healed.any():
                parts.append(f"Ready за {d.loc[healed, 'ready_s'].median():.1f} с")
            if (~healed).any():
                parts.append(f"після повернення Git {d.loc[~healed, 'after_git_up_ready_s'].median():.1f} с")
            t = "; ".join(parts)
            st = d["argo_status"].dropna().astype(str)
            if len(st):
                t += f"; статус Argo CD: {st.iloc[0][:110]}"
        rows.append(dict(scenario=title, question=q, reps=len(d), outcome=out, timing=t))
    table(pd.DataFrame(rows), "e6_failures", "Таблиця E6.1. Поведінка моделей при відмовах")


# ---------------------------------------------------------------- main
h("Додаткові експерименти", 1)
p("Сирі дані: `results/extra/*.csv`, ресурси `resources.csv`, версії `meta-*.json`. "
  "Права агентів для STRIDE: [`rbac/summary.md`](../rbac/summary.md).")
for fn in (e5, e6):
    try:
        fn()
    except Exception as e:  # partial data must still give a report
        p(f"> {fn.__name__}: немає даних або помилка ({type(e).__name__}: {e})")
(REP / "summary.md").write_text("\n".join(md) + "\n")
print(f"report -> {REP / 'summary.md'}")
