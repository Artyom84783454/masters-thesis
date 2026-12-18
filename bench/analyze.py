#!/usr/bin/env python3
"""Statistics, tables and figures for one results directory.

Usage: .venv/bin/python bench/analyze.py results/<run>
Writes results/<run>/report/: summary.md, tables/*.csv, figures/*.png (300 dpi)
"""
import json, pathlib, sys
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from scipy import stats

RUN = pathlib.Path(sys.argv[1])
REP = RUN / "report"
FIG, TAB = REP / "figures", REP / "tables"
for d in (FIG, TAB):
    d.mkdir(parents=True, exist_ok=True)
rng = np.random.default_rng(20261119)

# Fixed identity colours (validated categorical slots 1-3, all-pairs safe); never re-assigned.
VARIANTS = ["push", "hybrid", "poll"]
LABEL = {"push": "Push (Jenkins)", "hybrid": "Гібрид (Argo CD + webhook)", "poll": "Pull (Argo CD, опитування)",
         "pull": "Pull (Argo CD)"}
from plotstyle import COLOR, GRID, INK, INK2, apply as apply_style, dec  # спільний стиль рисунків записки

apply_style()

md = []
def h(text, level=2): md.extend(["", "#" * level + " " + text, ""])
def p(text=""): md.append(text)


def table(df, name, caption):
    df.to_csv(TAB / f"{name}.csv", index=False)
    show = df.copy()
    for c in show.columns:
        if c.endswith("_p") or c == "p_value":
            show[c] = show[c].map(lambda v: f"{v:.2e}")
        elif any(k in c for k in ("slope", "rho", "delta")):
            show[c] = show[c].map(lambda v: f"{v:.3f}")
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


def nice_log(axis):
    """Readable log axis: fixed round ticks, no 9x10^0 minor labels."""
    ticks = [1, 2, 3, 5, 10, 20, 30, 50, 100, 200, 300, 500, 1000]
    axis.set_major_locator(matplotlib.ticker.FixedLocator(ticks))
    axis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f"{v:g}"))
    axis.set_minor_formatter(matplotlib.ticker.NullFormatter())


def boot_ci(x, fn=np.median, b=5000):
    x = np.asarray(x, float)
    if len(x) < 3:
        return (np.nan, np.nan)
    s = [fn(rng.choice(x, len(x))) for _ in range(b)]
    return tuple(np.percentile(s, [2.5, 97.5]))


def describe(x):
    x = pd.Series(x).dropna().astype(float)
    lo, hi = boot_ci(x)
    return dict(n=len(x), median=x.median(), ci95_lo=lo, ci95_hi=hi, q1=x.quantile(.25), q3=x.quantile(.75),
                p90=x.quantile(.9), mean=x.mean(), std=x.std(), min=x.min(), max=x.max())


def cliffs_delta(a, b):
    a, b = np.asarray(a), np.asarray(b)
    gt = (a[:, None] > b[None, :]).sum()
    lt = (a[:, None] < b[None, :]).sum()
    return (gt - lt) / (len(a) * len(b))


def magnitude(d):
    d = abs(d)
    return "незначний" if d < .147 else "малий" if d < .33 else "середній" if d < .474 else "великий"


meta = json.loads((RUN / "meta.json").read_text())
p(f"# Результати експерименту: {RUN.name}")
p()
p(f"План: **{meta['plan']}**, старт {meta['started'][:16]}, seed {meta['seed']}, "
  f"опитування стану кожні {meta['poll_interval_s']} с, ліміт часу {meta['timeout_s']} с.")
p(f"Хост: {meta['host']['cpus']} CPU, {meta['host']['mem']} RAM, ядро {meta['host']['kernel']}. "
  f"Argo CD: {meta['argocd_cm']}.")

# ================================================================ E1
f = RUN / "e1_deploy.csv"
if f.exists():
    e1 = pd.read_csv(f)
    h("E1. Час доставлення зміни (commit -> усі N застосунків Ready)")
    timeouts = e1[e1["timeout"]]
    if len(timeouts):
        p(f"Перевищень ліміту часу: {len(timeouts)} з {len(e1)} (вилучено зі статистики).")
    e1 = e1[~e1["timeout"]].copy()
    e1["trigger_s"] = e1["tool_start_s"]
    e1["tool_exec_s"] = e1["tool_end_s"] - e1["tool_start_s"]
    e1["rollout_s"] = e1["ready_s"] - e1["all_applied_s"]

    rows = []
    for (v, n), g in e1.groupby(["variant", "n_apps"]):
        rows.append(dict(variant=LABEL[v], n_apps=n, **describe(g["ready_s"])))
    t = pd.DataFrame(rows)
    table(t, "e1_ready_summary", "Таблиця E1.1. Час commit -> Ready, с (медіана і 95% бутстреп-ДІ медіани)")

    rows = []
    for (v, n), g in e1.groupby(["variant", "n_apps"]):
        rows.append(dict(variant=LABEL[v], n_apps=n,
                         push_git_s=g["push_s"].median(),
                         trigger_s=g["trigger_s"].median(),
                         tool_exec_s=g["tool_exec_s"].median(),
                         first_applied_s=g["first_applied_s"].median(),
                         all_applied_s=g["all_applied_s"].median(),
                         rollout_s=g["rollout_s"].median(),
                         ready_s=g["ready_s"].median()))
    table(pd.DataFrame(rows), "e1_breakdown",
          "Таблиця E1.2. Декомпозиція затримки, медіани, с. trigger = commit -> старт збірки Jenkins / "
          "операції sync Argo CD; tool_exec = тривалість збірки/sync; rollout = усі специфікації застосовано -> Ready. "
          "Час операцій Argo CD зберігається з точністю до 1 с, тому його trigger/tool_exec округлені; "
          "first_applied/all_applied/ready виміряно опитуванням кластера кожні 0,5 с")

    # pairwise tests per N
    rows = []
    for n, g in e1.groupby("n_apps"):
        for a, b in (("push", "hybrid"), ("push", "poll"), ("hybrid", "poll")):
            x, y = g[g.variant == a]["ready_s"], g[g.variant == b]["ready_s"]
            if len(x) >= 3 and len(y) >= 3:
                u, pv = stats.mannwhitneyu(x, y, alternative="two-sided")
                d = cliffs_delta(x, y)
                rows.append(dict(n_apps=n, pair=f"{a} vs {b}", median_a=x.median(), median_b=y.median(),
                                 U=u, p_value=pv, cliffs_delta=d, effect=magnitude(d)))
    if rows:
        table(pd.DataFrame(rows), "e1_tests",
              "Таблиця E1.3. Попарне порівняння (Mann-Whitney U, двосторонній) і розмір ефекту (Cliff's delta)")

    # scaling: effect of N within a variant
    rows = []
    for v, g in e1.groupby("variant"):
        groups = [gg["ready_s"].values for _, gg in g.groupby("n_apps")]
        if len(groups) >= 2 and all(len(x) >= 3 for x in groups):
            kw = stats.kruskal(*groups)
            slope = stats.linregress(g["n_apps"], g["ready_s"])
            rho = stats.spearmanr(g["n_apps"], g["ready_s"])
            rows.append(dict(variant=LABEL[v], kruskal_H=kw.statistic, kruskal_p=kw.pvalue,
                             slope_s_per_app=slope.slope, slope_ci95=1.96 * slope.stderr,
                             intercept_s=slope.intercept, spearman_rho=rho.statistic, spearman_p=rho.pvalue))
    if rows:
        table(pd.DataFrame(rows), "e1_scaling",
              "Таблиця E1.4. Вплив кількості застосунків N: Kruskal-Wallis і лінійна модель ready = a + b*N")

    # Fig 1: distributions per N
    ns = sorted(e1["n_apps"].unique())
    fig, ax = plt.subplots(figsize=(7.2, 4.0))
    w = 0.25
    for i, v in enumerate(VARIANTS):
        data = [e1[(e1.variant == v) & (e1.n_apps == n)]["ready_s"].values for n in ns]
        pos = np.arange(len(ns)) + (i - 1) * w
        keep = [k for k, d in enumerate(data) if len(d)]
        if not keep:
            continue
        bp = ax.boxplot([data[k] for k in keep], positions=pos[keep], widths=w * 0.8, patch_artist=True,
                        showfliers=False, medianprops=dict(color=INK, linewidth=1.5),
                        whiskerprops=dict(color=INK2), capprops=dict(color=INK2))
        for b in bp["boxes"]:
            b.set(facecolor=COLOR[v], alpha=0.35, edgecolor=COLOR[v], linewidth=1.5)
        for k in keep:
            jitter = rng.uniform(-w * 0.25, w * 0.25, len(data[k]))
            ax.scatter(pos[k] + jitter, data[k], s=10, color=COLOR[v], zorder=3, linewidths=0)
        ax.plot([], [], color=COLOR[v], linewidth=6, alpha=0.6, label=LABEL[v])
    ax.set_yscale("log")
    ax.set_xticks(range(len(ns)), [f"N = {n}" for n in ns])
    ax.set_ylabel("commit → усі поди Ready, с (лог. шкала)")
    nice_log(ax.yaxis)
    ax.legend(loc="upper left", ncols=3, fontsize=8.5, bbox_to_anchor=(0, 1.12))
    savefig(fig, "e1_ready_by_n", "Рис. E1.1. Час доставлення зміни за моделями і кількістю застосунків "
            "(прямокутник = міжквартильний розмах, лінія = медіана, точки = окремі прогони)")

    # Fig 2: breakdown (stacked, medians of components)
    # per-run components that add up exactly to ready_s, so the bar end equals the shown total
    e1["c_wait"] = e1["tool_start_s"].clip(lower=0).fillna(0)
    e1["c_wait"] = np.minimum(e1["c_wait"], e1["all_applied_s"])
    e1["c_apply"] = e1["all_applied_s"] - e1["c_wait"]
    e1["c_roll"] = e1["ready_s"] - e1["all_applied_s"]
    parts = [("c_wait", "очікування запуску (webhook / опитування)", "#d4d4d4"),
             ("c_apply", "виконання і застосування (збірка / sync)", "#8f8f8f"),
             ("c_roll", "rollout подів до Ready", "#3c3c3c")]
    combos = [(v, n) for v in VARIANTS for n in ns if len(e1[(e1.variant == v) & (e1.n_apps == n)])]
    fig, ax = plt.subplots(figsize=(7.2, 0.42 * len(combos) + 1.2))
    y = np.arange(len(combos))[::-1]
    left = np.zeros(len(combos))
    for col, name, c in parts:
        vals = np.array([max(0.0, e1[(e1.variant == v) & (e1.n_apps == n)][col].mean()) for v, n in combos])
        vals = np.nan_to_num(vals)
        ax.barh(y, vals, left=left, color=c, edgecolor="white", linewidth=0.6, height=0.7, label=name)
        left += vals
    for yy, tot in zip(y, left):
        ax.text(tot + left.max() * 0.01, yy, f"{dec(tot)} с", va="center", fontsize=9, color=INK2)
    ax.set_yticks(y, [f"{LABEL[v].split(' (')[0]}, N={n}" for v, n in combos])
    ax.set_xlabel("середнє за 20 прогонів, с")
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.35 if len(combos) < 4 else -0.12), ncols=3, fontsize=9)
    ax.set_xlim(right=left.max() * 1.12)
    ax.grid(axis="y", visible=False)
    savefig(fig, "e1_breakdown", "Рис. E1.2. Складові затримки доставлення (середні значення складових, у сумі дають середній час commit -> Ready)")

    # Fig 3: ECDF at the largest N
    nmax = max(ns)
    fig, ax = plt.subplots(figsize=(7.2, 3.6))
    for v in VARIANTS:
        x = np.sort(e1[(e1.variant == v) & (e1.n_apps == nmax)]["ready_s"].values)
        if len(x):
            ax.step(x, np.arange(1, len(x) + 1) / len(x), where="post", color=COLOR[v], linewidth=2, label=LABEL[v])
    ax.set_xscale("log")
    nice_log(ax.xaxis)
    ax.set_xlabel(f"commit → Ready, с (лог. шкала), N = {nmax}")
    ax.set_ylabel("частка прогонів")
    ax.legend(loc="lower right", fontsize=8.5)
    savefig(fig, "e1_ecdf", f"Рис. E1.3. Емпірична функція розподілу затримки, N = {nmax}")

    # polling model check
    poll = e1[e1.variant == "poll"]
    if len(poll):
        cm = meta.get("argocd_cm", {})
        T = float(str(cm.get("timeout.reconciliation", "120s")).rstrip("s"))
        J = float(str(cm.get("timeout.reconciliation.jitter", "60s")).rstrip("s"))
        h("Перевірка моделі опитування", 3)
        trig = poll["trigger_s"].dropna()
        p(f"Налаштування: інтервал {T:.0f} с + jitter до {J:.0f} с. Наївна модель (commit у випадковий момент циклу) "
          f"дає очікування запуску в діапазоні 0..{T + J:.0f} с із середнім близько {(T + J / 2) / 2:.0f} с.")
        p(f"Уточнена модель: результат звіряння застаріває через T після попереднього звіряння, а застарілість "
          f"перевіряється на такті ресинхронізації інформера (той самий період {T:.0f} с) з випадковою затримкою до J, "
          f"тому верхня межа становить 2T + J = {2 * T + J:.0f} с.")
        p(f"Спостережене очікування запуску sync: медіана {trig.median():.1f} с, середнє {trig.mean():.1f} с, "
          f"максимум {trig.max():.1f} с; частка > {T + J:.0f} с (поза межею наївної моделі): "
          f"{(trig > T + J).mean() * 100:.0f}%; частка > {2 * T + J:.0f} с: {(trig > 2 * T + J).mean() * 100:.0f}%.")
        p()
        fig, ax = plt.subplots(figsize=(7.2, 3.2))
        bins = np.arange(0, max(2 * T + J, trig.max()) + 15, 15)
        ax.hist(trig, bins=bins, color=COLOR["poll"], edgecolor="white", linewidth=2)
        for x, txt in ((T + J, "T + J (наївна межа)"), (2 * T + J, "2T + J (уточнена)")):
            ax.axvline(x, color=INK2, linewidth=1.2, linestyle="--")
            right = x >= 2 * T + J
            ax.text(x, ax.get_ylim()[1] * (0.80 if right else 0.95), (txt + " ") if right else (" " + txt),
                    fontsize=9, color=INK2,
                    va="top", ha="right" if right else "left", backgroundcolor="white")
        ax.set_xlim(right=max(2 * T + J, trig.max()) + 45)
        ax.set_xlabel("commit → старт sync Argo CD, с")
        ax.set_ylabel("кількість прогонів")
        ax.grid(axis="x", visible=False)
        savefig(fig, "e1_poll_trigger_hist", "Рис. E1.4. Очікування запуску синхронізації при опитуванні "
                "і теоретичні межі")

# ================================================================ E2
f = RUN / "e2_drift.csv"
if f.exists():
    e2all = pd.read_csv(f)
    if "series" not in e2all:
        e2all["series"] = "isolated"
    e2 = e2all[e2all["series"] == "isolated"]
    h("E2. Дрейф конфігурації (ручна зміна в кластері)")
    rows = []
    for (v, k), g in e2.groupby(["variant", "drift"]):
        rows.append(dict(variant=LABEL[v], drift=k, runs=len(g),
                         restored_without_trigger=f"{g['restored_without_trigger'].mean() * 100:.0f}%",
                         trigger=g["trigger"].iloc[0],
                         spec_restored_median_s=g["spec_restored_s"].median(),
                         spec_restored_p90_s=g["spec_restored_s"].quantile(.9),
                         ready_median_s=g["ready_s"].median(), ready_max_s=g["ready_s"].max()))
    table(pd.DataFrame(rows), "e2_drift_summary",
          "Таблиця E2.1. Ізольований дрейф (backoff Argo CD скинуто перед кожним впливом). "
          "Для push час відраховується від наступного запуску конвеєра, без нього дрейф зберігається")

    kinds = ["scale", "image", "delete"]
    kind_ru = {"scale": "replicas 1 → 3", "image": "зміна образу", "delete": "видалення Deployment"}
    fig, ax = plt.subplots(figsize=(7.2, 3.6))
    w = 0.38
    for i, v in enumerate(["pull", "push"]):
        g = e2[e2.variant == v]
        if not len(g):
            continue
        vals = [g[g.drift == k]["ready_s"].median() for k in kinds]
        x = np.arange(len(kinds)) + (i - 0.5) * w
        ax.bar(x, vals, width=w - 0.02, color=COLOR[v], edgecolor="white", linewidth=2,
               label=LABEL[v] + (": автоматично" if v == "pull" else ": лише після нового запуску pipeline"))
        for xx, vv in zip(x, vals):
            if not np.isnan(vv):
                ax.text(xx, vv, dec(vv), ha="center", va="bottom", fontsize=9, color=INK2)
    ax.set_xticks(range(len(kinds)), [kind_ru[k] for k in kinds])
    ax.set_ylabel("до відновлення і Ready, с (медіана)")
    ax.set_ylim(top=np.nanmax(e2["ready_s"].groupby([e2.variant, e2.drift]).median().values) * 1.15)
    ax.legend(loc="lower left", bbox_to_anchor=(0, 1.02), fontsize=9)
    ax.grid(axis="x", visible=False)
    savefig(fig, "e2_drift", "Рис. E2.1. Час усунення ізольованого дрейфу. Push без запуску конвеєра дрейф не усуває")

    rep = e2all[e2all["series"].str.startswith("repeated")]
    if len(rep):
        h("E2b. Повторюваний дрейф і експоненційний backoff самовідновлення", 3)
        t = rep.pivot_table(index="rep", columns="series", values="spec_restored_s").reset_index()
        t.insert(1, "autoheal_attempts_before", rep.groupby("rep")["autoheal_attempts_before"].median().values)
        t = t.rename(columns={"rep": "drift_no"})
        table(t, "e2b_backoff", "Таблиця E2.2. Час відновлення при дрейфі поспіль (кожен наступний через 5 с "
              "після відновлення), с; за серіями")
        fig, ax = plt.subplots(figsize=(7.2, 3.4))
        for sname, g in rep.groupby("series"):
            ax.plot(g["rep"], g["spec_restored_s"], marker="o", markersize=6, linewidth=2, color=COLOR["pull"],
                    alpha=0.9, label="спостереження" if sname.endswith("-1") else None)
        k = np.arange(1, rep["rep"].max() + 1)
        # backoff after n = k-1 previous heals is min(2*3^(n-1), 300) s, counted from the previous heal;
        # the next drift is applied 5 s after that heal, so the expected wait is backoff - 5 s (never below 0)
        n_prev = k - 1
        theo = np.where(n_prev == 0, 0.0, np.maximum(0.0, np.minimum(2 * 3.0 ** (n_prev - 1), 300) - 5))
        ax.plot(k, theo, color=INK2, linestyle="--", linewidth=1.2,
                label="модель: min(2·3^(n−1), 300) − 5 с, n = виправлень до впливу")
        ax.set_xlabel("номер впливу поспіль")
        ax.set_ylabel("до відновлення специфікації, с")
        ax.set_xticks(k)
        ax.legend(loc="upper left", fontsize=8.5)
        savefig(fig, "e2b_backoff", "Рис. E2.2. Зростання часу самовідновлення при повторюваному дрейфі")

# ================================================================ E4
f = RUN / "e4_rollback.csv"
if f.exists():
    e4 = pd.read_csv(f)
    h("E4. Відкат невдалого релізу через git revert")
    e4ok = e4[~e4["timeout"]]
    rows = []
    for v, g in e4ok.groupby("variant"):
        d = describe(g["ready_s"])
        rows.append(dict(variant=LABEL[v], runs=d["n"], rollback_median_s=d["median"], ci95_lo=d["ci95_lo"],
                         ci95_hi=d["ci95_hi"], p90_s=d["p90"], max_s=d["max"],
                         broken_release_applied_median_s=g["bad_applied_s"].median()))
    table(pd.DataFrame(rows), "e4_rollback_summary",
          "Таблиця E4.1. Відкат: git revert -> усі N застосунків знову Ready, с; "
          "і як швидко невдалий реліз потрапляв у кластер")

    fig, ax = plt.subplots(figsize=(7.2, 3.4))
    present = [v for v in VARIANTS if len(e4ok[e4ok.variant == v])]
    for i, v in enumerate(present):
        x = e4ok[e4ok.variant == v]["ready_s"].values
        bp = ax.boxplot([x], positions=[i], widths=0.5, patch_artist=True, showfliers=False, orientation="horizontal",
                        medianprops=dict(color=INK, linewidth=1.5))
        bp["boxes"][0].set(facecolor=COLOR[v], alpha=0.35, edgecolor=COLOR[v], linewidth=1.5)
        ax.scatter(x, i + rng.uniform(-0.12, 0.12, len(x)), s=12, color=COLOR[v], zorder=3, linewidths=0)
    ax.set_yticks(range(len(present)), [LABEL[v] for v in present])
    ax.set_xscale("log")
    nice_log(ax.xaxis)
    ax.set_xlabel(f"git revert → Ready, с (лог. шкала), N = {int(e4['n_apps'].iloc[0])}")
    ax.grid(axis="y", visible=False)
    savefig(fig, "e4_rollback", "Рис. E4.1. Час відкату невдалого релізу")

# ================================================================ E3 / resources
f = RUN / "resources.csv"
if f.exists():
    r = pd.read_csv(f)
    r = r[r["source"] != "sampler"].copy()
    r["value"] = pd.to_numeric(r["value"], errors="coerce")
    h("E3. Накладні витрати")

    def tool_series(df, model):
        """Per-timestamp CPU (millicores) and memory (MiB) of the GitOps tooling itself."""
        if model == "push":
            d = df[(df.source == "docker") & (df.component == "jenkins")]
            cpu = d[d.metric == "cpu_pct"].set_index("ts")["value"] * 10   # % of one core -> millicores
            mem = d[d.metric == "mem_mib"].set_index("ts")["value"]
        else:
            d = df[(df.source == "k8s-top:gitops-pull") & df.component.str.startswith("argocd")]
            cpu = d[d.metric == "cpu_m"].groupby("ts")["value"].sum()
            mem = d[d.metric == "mem_mib"].groupby("ts")["value"].sum()
        return cpu, mem

    rows = []
    for model, ph in (("push", "e3-idle-push"), ("pull", "e3-idle-pull")):
        d = r[r.phase == ph]
        if not len(d):
            continue
        cpu, mem = tool_series(d, model)
        ctx = "gitops-push" if model == "push" else "gitops-pull"
        node = d[(d.source == "docker") & (d.component == ctx)]
        api = d[(d.source == f"k8s-top:{ctx}") & (d.component == "kube-apiserver")]
        req = d[(d.source == f"apiserver:{ctx}")]
        def rate(metric):
            s = req[req.metric == metric].sort_values("ts")
            if len(s) < 2:
                return np.nan
            return (s["value"].iloc[-1] - s["value"].iloc[0]) / (s["ts"].iloc[-1] - s["ts"].iloc[0]) * 60
        rows.append(dict(
            model=LABEL[model], samples=len(cpu),
            tool_cpu_m_mean=cpu.mean(), tool_cpu_m_p95=cpu.quantile(.95), tool_mem_mib_mean=mem.mean(),
            node_mem_mib_mean=node[node.metric == "mem_mib"]["value"].mean(),
            node_cpu_pct_mean=node[node.metric == "cpu_pct"]["value"].mean(),
            apiserver_mem_mib=api[api.metric == "mem_mib"]["value"].mean(),
            apiserver_cpu_m=api[api.metric == "cpu_m"]["value"].mean(),
            api_req_per_min=rate("requests_total"), api_list_per_min=rate("requests_LIST"),
            api_watch_per_min=rate("requests_WATCH")))
    if rows:
        idle = pd.DataFrame(rows)
        table(idle, "e3_idle", "Таблиця E3.1. Простій (без змін): ресурси GitOps-інструмента "
              "(Jenkins поза кластером / сума подів Argo CD), вузла кластера і API server")

        # git polling load
        g = r[(r.source == "argocd") & (r.phase == "e3-idle-pull")]
        lsr = g[g.metric == "argocd_git_request_total:ls-remote"].sort_values("ts")
        if len(lsr) >= 2:
            hrs = (lsr["ts"].iloc[-1] - lsr["ts"].iloc[0]) / 3600
            p(f"Навантаження на Git у простої (pull): {(lsr['value'].iloc[-1] - lsr['value'].iloc[0]) / hrs:.1f} "
              f"запитів ls-remote за годину на 1 застосунок Argo CD. Push у простої до Git не звертається.")
            p()

        fig, axes = plt.subplots(1, 2, figsize=(7.2, 3.0))
        for ax, col, title in ((axes[0], "tool_mem_mib_mean", "пам'ять інструмента, МіБ"),
                               (axes[1], "api_req_per_min", "запити до API server, за хв")):
            models = ["push" if "Push" in m else "pull" for m in idle["model"]]
            ax.bar(range(len(idle)), idle[col], color=[COLOR[m] for m in models], edgecolor="white", linewidth=2,
                   width=0.6)
            for i, v in enumerate(idle[col]):
                ax.text(i, v, f"{v:.0f}", ha="center", va="bottom", fontsize=9, color=INK2)
            ax.set_xticks(range(len(idle)), [LABEL[m].split(" (")[0] for m in models])
            ax.set_title(title, fontsize=9.5, color=INK, loc="left")
            ax.grid(axis="x", visible=False)
        savefig(fig, "e3_idle", "Рис. E3.1. Накладні витрати в простої")

    # load: tool CPU during the largest E1 series vs idle
    rows = []
    for model, variants in (("push", ["push"]), ("pull", ["hybrid", "poll"])):
        for v in variants:
            phs = sorted({ph for ph in r.phase.unique() if ph.startswith(f"e1-{v}-n") and not ph.endswith("setup")},
                         key=lambda s: int(s.split("-n")[1]))
            for ph in phs:
                cpu, mem = tool_series(r[r.phase == ph], model)
                if len(cpu):
                    rows.append(dict(variant=LABEL[v], phase=ph, samples=len(cpu), tool_cpu_m_mean=cpu.mean(),
                                     tool_cpu_m_max=cpu.max(), tool_mem_mib_mean=mem.mean(), tool_mem_mib_max=mem.max()))
    if rows:
        table(pd.DataFrame(rows), "e3_load", "Таблиця E3.2. Ресурси GitOps-інструмента під час серій E1")

    # background load of the whole host per phase (recorded from the resumed part of the run on)
    hst = r[r.source == "host"]
    if len(hst):
        rows = []
        for ph, g in hst.groupby("phase"):
            if ph in ("unknown", "done") or ph.endswith("setup") or ph.startswith("settle"):
                continue
            cpu = g[g.metric == "cpu_busy_pct"]["value"]
            rows.append(dict(phase=ph, samples=len(cpu), host_cpu_busy_mean_pct=cpu.mean(),
                             host_cpu_busy_p95_pct=cpu.quantile(.95),
                             mem_available_min_mib=g[g.metric == "mem_available_mib"]["value"].min(),
                             swap_used_max_mib=g[g.metric == "swap_used_mib"]["value"].max()))
        if rows:
            table(pd.DataFrame(rows), "host_load", "Таблиця E3.3. Фонове навантаження всього хоста під час фаз "
                  "(завантаженість CPU, мінімум вільної пам'яті, максимум swap)")

    # timeline figure of tool memory
    # sessions were days apart: compress pauses > 10 min to 1 min and mark them, break lines where a tool had no data
    fig, ax = plt.subplots(figsize=(7.2, 3.2))
    t_all = np.sort(r["ts"].unique())
    gaps = np.diff(t_all)
    big = gaps > 600
    starts, cut = t_all[1:][big], np.cumsum(gaps[big] - 60)
    def comp(t):
        t = np.asarray(t, float)
        i = np.searchsorted(starts, t, side="right")
        return (t - t_all[0] - np.where(i > 0, cut[np.maximum(i - 1, 0)], 0)) / 3600
    for x in comp(starts):
        ax.axvline(x, color=INK2, linewidth=0.8, linestyle=":")
    for model in ("push", "pull"):
        cpu, mem = tool_series(r, model)
        if len(mem):
            mem = mem.sort_index()
            t = mem.index.values.astype(float)
            x, yv = comp(t), mem.values.astype(float)
            brk = np.where(np.diff(t) > 120)[0] + 1
            x, yv = np.insert(x, brk, np.nan), np.insert(yv, brk, np.nan)
            ax.plot(x, yv, color=COLOR[model], linewidth=1.6, label=LABEL[model])
    ax.plot([], [], color=INK2, linewidth=0.8, linestyle=":", label="перерва між сесіями")
    ax.set_xlabel("час вимірювань без перерв між сесіями, год")
    ax.set_ylabel("пам'ять інструмента, МіБ")
    ax.set_ylim(bottom=0)
    ax.legend(loc="lower center", bbox_to_anchor=(0.5, 1.0), ncols=3, fontsize=8.5)
    savefig(fig, "resources_timeline", "Рис. E3.2. Пам'ять GitOps-інструмента протягом усього прогону")

(REP / "summary.md").write_text("\n".join(md) + "\n")
print(f"report -> {REP / 'summary.md'}")
