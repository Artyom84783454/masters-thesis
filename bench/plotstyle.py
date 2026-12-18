"""Спільний стиль рисунків записки: шрифт як у тексті (Times New Roman), стримана палітра.

Кожна модель має сталий колір на всіх рисунках: push – графітовий, гібрид – бурштиновий, pull – сіро-синій.
Світлі відтінки – для другорядних серій (паралельний push, опитування T = 30 с). У чорно-білому друці
три основні кольори дають різну яскравість (темний, середній, світлий).
"""
PUSH, HYBRID, PULL = "#2b2b2b", "#e39b00", "#5f86ad"
PUSH_LIGHT, PULL_LIGHT, PULL_DARK = "#9a9a9a", "#a9c1d9", "#2f5576"
INK, INK2, GRID = "#1a1a1a", "#4d4d4d", "#e6e6e6"

COLOR = {"push": PUSH, "hybrid": HYBRID, "poll": PULL, "pull": PULL,
         "push_seq": PUSH, "push_par": PUSH_LIGHT, "poll120": PULL, "poll30": PULL_LIGHT}
T_COLOR = {30: PULL_LIGHT, 60: PULL, 120: PULL_DARK}   # інтервал опитування: світліший = коротший


def dec(v, digits=1):
    """Число з десятковою комою для підписів на рисунках."""
    return f"{v:.{digits}f}".replace(".", ",")


def apply(font_size=11):
    import locale

    import matplotlib.pyplot as plt
    for name in ("uk_UA.UTF-8", "uk_UA.utf8", "uk_UA", "Ukrainian_Ukraine.1251"):   # десяткова кома на осях
        try:
            locale.setlocale(locale.LC_NUMERIC, name)
            break
        except locale.Error:
            continue
    plt.rcParams.update({
        "figure.dpi": 110, "savefig.dpi": 300, "font.size": font_size,
        "font.family": "serif", "font.serif": ["Times New Roman", "Liberation Serif", "DejaVu Serif"],
        "mathtext.fontset": "stix", "axes.edgecolor": INK2, "axes.labelcolor": INK, "axes.linewidth": 0.8,
        "xtick.color": INK2, "ytick.color": INK2, "axes.grid": True, "grid.color": GRID, "grid.linewidth": 0.7,
        "axes.axisbelow": True, "axes.spines.top": False, "axes.spines.right": False, "legend.frameon": False,
        "figure.facecolor": "white", "axes.facecolor": "white", "axes.titleweight": "normal",
        "axes.formatter.use_locale": True,
    })
