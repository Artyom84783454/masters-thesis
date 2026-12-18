#!/usr/bin/env python3
"""Аналітична модель багатьох кластерів (частина H2, без стенда).

Одна зміна (зміна тегу образу) доставляється в K однакових кластерів, у кожному N = 10 застосунків.
Усі параметри беруться лише з вимірювань на одному кластері:
  results/full/e1_deploy.csv              E1: фази доставлення за прогонами (N = 10, по 20 прогонів)
  results/full/report/tables/e3_idle.csv   E3: витрати в простої
  results/extra/e1_deploy.csv             E5: опитування з T = 30 с (N = 10, 10 прогонів)
  results/extra/report/tables/e5_interval.csv  E5: запити до Git при T = 30/60/120 с

Час "на весь парк" = commit -> усі K*N застосунків Ready.
  push, послідовно: старт збірки + (K-1) тривалостей apply + (apply + rollout) останнього кластера
  push, паралельно:      старт збірки + max за K кластерами (apply + rollout); ідеал без конкуренції за CPU Jenkins
  гібрид:                max за K кластерами часу гібрида (webhook у кожен Argo CD одночасно)
  опитування:           max за K кластерами (очікування циклу + sync і rollout); фази опитування кластерів незалежні
Для max за K використовується точний розподіл F(x)^K емпіричної вибірки; сума для послідовного push
рахується методом Монте-Карло. Лише стандартна бібліотека; рисунок будується, якщо встановлено matplotlib.

Запуск: python3 bench/model_multicluster.py [results/full [results/extra [results/model]]]
"""
import csv, json, math, pathlib, random, statistics, sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
FULL = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "results/full"
EXTRA = pathlib.Path(sys.argv[2]) if len(sys.argv) > 2 else ROOT / "results/extra"
OUT = pathlib.Path(sys.argv[3]) if len(sys.argv) > 3 else ROOT / "results/model"
TAB, FIG = OUT / "tables", OUT / "figures"
for d in (TAB, FIG):
    d.mkdir(parents=True, exist_ok=True)

SEED, DRAWS, N_APPS = 20261119, 4000, 10
K_TABLE = (1, 5, 10, 20, 50, 100)
K_CURVE = range(1, 101)
T120, J120, T30, J30 = 120, 60, 30, 15

LABEL = {"push_seq": "Push (Jenkins), послідовно", "push_par": "Push (Jenkins), паралельно (ідеал)",
         "hybrid": "Гібрид (Argo CD + webhook)", "poll120": "Pull (Argo CD), опитування T = 120 с",
         "poll30": "Pull (Argo CD), опитування T = 30 с"}
from plotstyle import COLOR, GRID, INK, INK2, apply as apply_style  # спільний стиль рисунків записки


def rows(path):
    with open(path, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def runs(data, variant, n=N_APPS):
    return [r for r in data if r["variant"] == variant and (n is None or int(r["n_apps"]) == n)
            and r["timeout"] == "False"]


def col(rs, f):
    return [f(r) for r in rs]


start = lambda r: float(r["tool_start_s"])
ready = lambda r: float(r["ready_s"])
e1, ex = rows(FULL / "e1_deploy.csv"), rows(EXTRA / "e1_deploy.csv")
idle = {r["model"].split(" ")[0].lower(): r for r in rows(FULL / "report/tables/e3_idle.csv")}
e5 = {int(r["T_s"]): r for r in rows(EXTRA / "report/tables/e5_interval.csv")}

push, hyb, poll, p30 = runs(e1, "push"), runs(e1, "hybrid"), runs(e1, "poll"), runs(ex, "poll30")
S = {  # емпіричні вибірки, с
    "push_pre": col(push, start),                                          # commit -> старт збірки Jenkins
    "push_exec": col(push, lambda r: float(r["tool_end_s"]) - start(r)),   # збірка: checkout + kubectl apply
    "push_post": col(push, lambda r: ready(r) - start(r)),                 # старт збірки -> Ready
    "hybrid": col(hyb, ready),
    "poll_trig": col(runs(e1, "poll", None), start),                       # очікування циклу, усі 60 прогонів (від N не залежить)
    "poll_post": col(poll, lambda r: max(0.0, ready(r) - start(r))),       # sync + rollout при N = 10
    "p30_trig": col(p30, start), "p30_post": col(p30, lambda r: max(0.0, ready(r) - start(r))),
}


# ---------- точні розподіли на емпіричних вибірках ----------
def dist(values):
    """Дискретний розподіл: відсортовані (значення, імовірність)."""
    w = 1 / len(values)
    return sorted((v, w) for v in values)


def conv(a, b):
    """Сума незалежних величин."""
    acc = {}
    for x, p in a:
        for y, q in b:
            acc[round(x + y, 4)] = acc.get(round(x + y, 4), 0) + p * q
    return sorted(acc.items())


def max_k(d, k):
    """Максимум k незалежних копій: P(max <= x) = F(x)^k."""
    out, cdf, prev = [], 0.0, 0.0
    for x, p in d:
        cdf += p
        cur = min(1.0, cdf) ** k
        out.append((x, cur - prev))
        prev = cur
    return out


def quant(d, q):
    c = 0.0
    for i, (x, p) in enumerate(d):
        c += p
        if abs(c - q) < 1e-9 and i + 1 < len(d):  # рівно на межі: середнє сусідніх, як медіана вибірки
            return (x + d[i + 1][0]) / 2
        if c > q:
            return x
    return d[-1][0]


per_cluster = {
    "hybrid": dist(S["hybrid"]),
    "poll120": conv(dist(S["poll_trig"]), dist(S["poll_post"])),
    "poll30": conv(dist(S["p30_trig"]), dist(S["p30_post"])),
}
pre, post = dist(S["push_pre"]), dist(S["push_post"])
rng = random.Random(SEED)


def fleet(variant, k):
    """Розподіл часу на весь парк із k кластерів (список (значення, імовірність)) або вибірка."""
    if variant in per_cluster:
        return max_k(per_cluster[variant], k)
    if variant == "push_par":
        return conv(pre, max_k(post, k))
    # push_seq: старт + (k-1) apply + (apply + rollout) останнього; Монте-Карло
    xs = [rng.choice(S["push_pre"]) + sum(rng.choices(S["push_exec"], k=k - 1)) + rng.choice(S["push_post"])
          for _ in range(DRAWS)]
    return dist(xs)


def stats(d):
    return {"median": quant(d, .5), "p10": quant(d, .1), "p90": quant(d, .9), "max": d[-1][0]}


VARIANTS = ("push_seq", "push_par", "hybrid", "poll120", "poll30")
curve = {v: {k: stats(fleet(v, k)) for k in K_CURVE} for v in VARIANTS}
bound = {"poll120": 2 * T120 + J120 + statistics.median(S["poll_post"]),
         "poll30": 2 * T30 + J30 + statistics.median(S["p30_post"])}

# ---------- таблиці ----------
md = ["# Модель багатьох кластерів (аналітика на виміряних параметрах)", "",
      f"Одна зміна доставляється в K однакових кластерів, у кожному N = {N_APPS} застосунків. "
      "Параметри лише з вимірювань на одному кластері: E1 (`results/full/e1_deploy.csv`, по 20 прогонів при N = 10), "
      "E3 (`e3_idle.csv`), E5 (`results/extra`, 10 прогонів при T = 30 с). Це модель, а не вимірювання багатьох кластерів.", ""]


def write(name, header, data, caption):
    with open(TAB / f"{name}.csv", "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f); w.writerow(header); w.writerows(data)
    md.extend([f"**{caption}** (`tables/{name}.csv`)", "", "| " + " | ".join(header) + " |",
               "|" + "---|" * len(header)] + ["| " + " | ".join(str(c) for c in r) + " |" for r in data] + [""])


f1 = lambda x: f"{x:.1f}"
med = lambda xs: statistics.median(xs)
pull_node_mem = float(idle["pull"]["node_mem_mib_mean"]) - float(idle["push"]["node_mem_mib_mean"])
pull_node_cpu = (float(idle["pull"]["node_cpu_pct_mean"]) - float(idle["push"]["node_cpu_pct_mean"])) * 10  # % одного ядра -> mCPU
argo_mem, argo_cpu = float(idle["pull"]["tool_mem_mib_mean"]), float(idle["pull"]["tool_cpu_m_mean"])
api_mem = float(idle["pull"]["apiserver_mem_mib"]) - float(idle["push"]["apiserver_mem_mib"])
jen_mem, jen_cpu = float(idle["push"]["tool_mem_mib_mean"]), float(idle["push"]["tool_cpu_m_mean"])
git = {t: float(e5[t]["git_ls_remote_per_h"]) for t in (30, 60, 120)}

write("mc_params", ["параметр", "значення", "джерело"], [
    ["push: commit -> старт збірки, с (медіана)", f1(med(S["push_pre"])), "E1, push, N = 10"],
    ["push: тривалість збірки (checkout + apply), с (медіана)", f"{med(S['push_exec']):.2f}", "E1, push, N = 10"],
    ["push: старт збірки -> Ready, с (медіана)", f1(med(S["push_post"])), "E1, push, N = 10"],
    ["гібрид: commit -> Ready, с (медіана)", f1(med(S["hybrid"])), "E1, hybrid, N = 10"],
    ["опитування T = 120 с: очікування циклу, с (медіана / макс.), 60 прогонів", f"{med(S['poll_trig']):.1f} / {max(S['poll_trig']):.1f}", "E1, poll, усі N"],
    ["опитування: sync + rollout, с (медіана)", f1(med(S["poll_post"])), "E1, poll, N = 10"],
    ["опитування T = 30 с: очікування циклу, с (медіана / макс.), 10 прогонів", f"{med(S['p30_trig']):.1f} / {max(S['p30_trig']):.1f}", "E5"],
    ["pull у простої: Argo CD, mCPU / МіБ", f"{argo_cpu:.1f} / {argo_mem:.1f}", "E3"],
    ["pull у простої: приріст kube-apiserver, МіБ", f1(api_mem), "E3, metrics-server"],
    ["pull у простої: приріст вузла загалом, mCPU / МіБ", f"{pull_node_cpu:.1f} / {pull_node_mem:.1f}", "E3, docker stats вузла"],
    ["push у простої: Jenkins поза кластерами, mCPU / МіБ", f"{jen_cpu:.1f} / {jen_mem:.1f}", "E3"],
    ["запити ls-remote до Git на 1 Application за годину, T = 120 / 60 / 30 с", f"{git[120]:.1f} / {git[60]:.1f} / {git[30]:.1f}", "E3, E5"],
], "Таблиця M.1. Параметри моделі (усі виміряні на одному кластері)")

data = []
for k in K_TABLE:
    data.append([k] + [f"{curve[v][k]['median']:.1f} [{curve[v][k]['p90']:.1f}]" for v in VARIANTS])
write("mc_delivery", ["K"] + [LABEL[v] for v in VARIANTS], data,
      f"Таблиця M.2. Час commit -> усі K*{N_APPS} застосунків Ready, с: медіана [p90]")
md.append(f"Межа опитування при K -> нескінченність: 2T + J + sync/rollout = {bound['poll120']:.0f} с (T = 120 с) "
          f"і {bound['poll30']:.0f} с (T = 30 с). Емпіричний максимум обмежений спостереженою вибіркою, тому "
          "при великих K модель опитування трохи занижує хвіст.\n")

# перетини: з якого K послідовний push повільніший за опитування. push зростає лінійно: push(1) + slope*(K-1)
slope = statistics.mean(S["push_exec"])
k_lin = lambda target: math.ceil((target - curve["push_seq"][1]["median"]) / slope) + 1
cross = {v: (k_lin(curve[v][max(K_CURVE)]["median"]), k_lin(bound[v])) for v in ("poll120", "poll30")}
md.append(f"Послідовний push (зростання {slope:.2f} с на кластер) стає повільнішим за опитування при K >= {cross['poll120'][0]}–"
          f"{cross['poll120'][1]} для T = 120 с і при K >= {cross['poll30'][0]}–{cross['poll30'][1]} для T = 30 с "
          "(перше число за медіаною моделі при K = 100, друге за межею 2T + J; K > 100 – лінійна екстраполяція). "
          "Гібрид швидший за push при будь-якому K.\n")

data = []
for k in K_TABLE:
    data.append([k, f"{jen_mem:.0f}", f"{k * argo_mem:.0f}", f"{k * pull_node_mem:.0f}", f"{k * (argo_mem + api_mem):.0f}",
                 f"{k * pull_node_cpu:.0f}", f"{k * git[120]:.0f}", f"{k * git[30]:.0f}", k, 0])
write("mc_overhead", ["K", "push: Jenkins поза кластерами, МіБ", "pull: Argo CD, МіБ", "pull: вузли загалом, МіБ",
                      "pull: Argo CD + kube-apiserver, МіБ", "pull: вузли, mCPU", "pull: ls-remote/год, T = 120 с",
                      "pull: ls-remote/год, T = 30 с", "push: kubeconfig із правом запису в CI", "pull: вхідних облікових даних"],
      data, "Таблиця M.3. Постійні витрати в простої для парку з K кластерів (по 1 Application на кластер)")
be_node = math.floor(jen_mem / pull_node_mem) + 1
be_argo = math.floor(jen_mem / argo_mem) + 1
md.append(f"Сумарна пам'ять pull-агентів перевищує пам'ять одного Jenkins при K >= {be_node} (за вузлом загалом) "
          f"або K >= {be_argo} (лише поди Argo CD). Витрати pull зростають лінійно з K і лежать усередині кластерів; "
          "витрати push у простої від K не залежать і винесені за межі кластерів. "
          f"У перерахунку на один кластер стенда (4 vCPU, 4 ГіБ) pull забирає {pull_node_mem / 4096 * 100:.1f} % пам'яті і "
          f"{pull_node_cpu / 4000 * 100:.2f} % CPU вузла. Навантаження на спільний Git-сервер при K = 100: "
          f"{100 * git[120] / 3600:.2f} запиту/с при T = 120 с і {100 * git[30] / 3600:.2f} запиту/с при T = 30 с.\n")

md += ["## Припущення", "",
       "- Кластери однакові, по 1 Application на кластер; мережева затримка до API server і до Git нульова (як на стенді).",
       "- Push, послідовно: тривалість збірки загалом (checkout + apply) повторюється для кожного кластера; це верхня оцінка, checkout насправді один.",
       "- Push, паралельно: Jenkins застосовує всі K кластерів одночасно без конкуренції за CPU; це нижня оцінка, не вимірювалась.",
       "- Гібрид: Gitea надсилає K webhook одночасно, Git витримує K одночасних fetch без сповільнення (не вимірювалось).",
       "- Опитування: фази циклів опитування різних кластерів незалежні (jitter їх рандомізує).",
       "- Витрати в простої лінійні за K; пам'ять Jenkins під навантаженням (до 885 МіБ при N = 50, E3.2) зі зростанням K не моделювалась.",
       "- Приріст пам'яті вузла (docker stats, 311 МіБ) менший за суму Argo CD + kube-apiserver за metrics-server (390 МіБ): джерела "
       "рахують пам'ять по-різному, тому в таблиці M.3 наведено обидві оцінки.",
       "- Схема hub-spoke (один Argo CD керує багатьма кластерами ззовні) не моделювалась.", ""]

(OUT / "summary.md").write_text("\n".join(md) + "\n", encoding="utf-8")
with open(TAB / "mc_delivery_curve.csv", "w", encoding="utf-8", newline="") as f:
    w = csv.writer(f); w.writerow(["variant", "K", "median", "p10", "p90"])
    for v in VARIANTS:
        for k in K_CURVE:
            c = curve[v][k]; w.writerow([v, k, round(c["median"], 2), round(c["p10"], 2), round(c["p90"], 2)])
(OUT / "meta.json").write_text(json.dumps({"seed": SEED, "draws_push_seq": DRAWS, "n_apps": N_APPS,
                                           "sources": [str(FULL), str(EXTRA)]}, ensure_ascii=False, indent=1))

# ---------- рисунок (якщо є matplotlib) ----------
try:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
except ImportError:
    print("matplotlib не встановлено: таблиці готові, рисунок пропущено")
else:
    apply_style()
    from matplotlib.ticker import FixedLocator, FuncFormatter, NullLocator
    num = FuncFormatter(lambda x, _: f"{x:,.0f}".replace(",", " "))  # 1 000: пробіл як розділювач тисяч

    def axes_k(ax, yticks):
        ax.set_xscale("log"); ax.set_yscale("log")
        for axis, ticks in ((ax.xaxis, [1, 2, 5, 10, 20, 50, 100]), (ax.yaxis, yticks)):
            axis.set_major_locator(FixedLocator(ticks)); axis.set_minor_locator(NullLocator())
            axis.set_major_formatter(num)
        ax.set_xlim(0.9, 110); ax.set_xlabel("кількість кластерів K")

    fig, (a1, a2) = plt.subplots(1, 2, figsize=(8.6, 4.2))
    ks = list(K_CURVE)
    for v in VARIANTS:
        a1.plot(ks, [curve[v][k]["median"] for k in ks], color=COLOR[v], lw=2, label=LABEL[v])
        a1.fill_between(ks, [curve[v][k]["p10"] for k in ks], [curve[v][k]["p90"] for k in ks], color=COLOR[v], alpha=.15, lw=0)
    for v, t, above in (("poll120", "межа 2T + J, T = 120 с", True), ("poll30", "межа 2T + J, T = 30 с", False)):
        a1.axhline(bound[v], color=COLOR[v], ls="--", lw=1)
        a1.text(1.0, bound[v] * (1.04 if above else 0.96), t, fontsize=8.5, color=INK2, va="bottom" if above else "top")
    axes_k(a1, [5, 10, 20, 50, 100, 200, 300])
    a1.set_ylim(3.5, 420)
    a1.set_ylabel(f"commit → усі K×{N_APPS} застосунків Ready, с")
    a1.set_title("Час доставки на весь парк (медіана, смуга p10–p90)", loc="left", fontsize=10)
    a1.legend(loc="upper left", bbox_to_anchor=(-0.02, -0.17), ncols=1, fontsize=9)
    a2.plot(ks, [jen_mem] * len(ks), color=COLOR["push_seq"], lw=2, label="Push: Jenkins поза кластерами")
    a2.plot(ks, [k * pull_node_mem for k in ks], color=COLOR["poll120"], lw=2, label="Pull: приріст вузлів кластерів")
    a2.plot(ks, [k * argo_mem for k in ks], color=COLOR["poll120"], lw=1.2, ls=":", label="Pull: лише поди Argo CD")
    a2.annotate(f"pull > push з K = {be_node}", xy=(be_node, be_node * pull_node_mem), xytext=(3.5, 260),
                fontsize=9, color=INK2, arrowprops=dict(arrowstyle="->", color=INK2, lw=0.8))
    axes_k(a2, [200, 500, 1000, 2000, 5000, 10000, 30000])
    a2.set_ylabel("пам'ять у простої, МіБ")
    a2.set_title("Постійні витрати пам'яті", loc="left", fontsize=10)
    a2.legend(loc="upper left", bbox_to_anchor=(-0.02, -0.17), ncols=1, fontsize=9)
    fig.tight_layout(); fig.savefig(FIG / "mc_model.png", bbox_inches="tight"); plt.close(fig)
    md.append("![Рис. M.1. Модель багатьох кластерів: час доставлення і постійні витрати](figures/mc_model.png)\n")
    (OUT / "summary.md").write_text("\n".join(md) + "\n", encoding="utf-8")
print((OUT / "summary.md").read_text(encoding="utf-8"))
