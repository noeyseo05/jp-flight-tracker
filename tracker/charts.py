"""Discord 리포트에 붙이는 그래프(PNG). Discord 기본 화면에 맞춰 어두운 배경으로 그린다."""

from __future__ import annotations

import io
from datetime import date, timedelta
from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.dates as mdates  # noqa: E402
from matplotlib import font_manager  # noqa: E402
from matplotlib.figure import Figure  # noqa: E402
from matplotlib.lines import Line2D  # noqa: E402
from matplotlib.ticker import FuncFormatter, MaxNLocator  # noqa: E402

from .fares import MIN_COMPARE, Fares  # noqa: E402
from .models import AIRLINE_NAMES, airline_codes  # noqa: E402
from .movement import CITY_KO, KST, fmt_man, fmt_pct, md  # noqa: E402

ASSETS = Path(__file__).parent / "assets"
for _f in ("NanumGothic.ttf", "NanumGothicBold.ttf"):
    font_manager.fontManager.addfont(ASSETS / _f)
FONT, BOLD = "NanumGothic", 600  # NanumGothicBold의 굵기 값

SURFACE, INK, INK2, GRID, BASE = "#191919", "#efefef", "#9c9c9c", "#303030", "#474747"
# 색은 항공사·도시에 고정한다 (어떤 것이 빠져도 나머지 색은 그대로)
AIRLINE_COLOR = {"7C": "#338ced", "KE": "#e76624", "LJ": "#00a888"}
CITY_COLOR = {"tokyo": "#338ced", "osaka": "#e76624", "fukuoka": "#00a888", "sapporo": "#d28e05"}
OTHER = "#9c9c9c"
PANEL = {"tokyo": "도쿄 (나리타·하네다)"}


def _axes_style(ax) -> None:
    ax.set_facecolor(SURFACE)
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.spines["bottom"].set_color(BASE)
    ax.grid(axis="y", color=GRID, linewidth=1)
    ax.set_axisbelow(True)
    ax.tick_params(colors=INK2, labelsize=15, length=0, pad=6)
    for t in ax.get_xticklabels() + ax.get_yticklabels():
        t.set_fontfamily(FONT)


def _header(fig: Figure, title: str, sub: str) -> None:
    fig.text(0.035, 0.955, title, color=INK, fontsize=25, fontweight=BOLD, family=FONT, va="top")
    fig.text(0.035, 0.895, sub, color=INK2, fontsize=16, family=FONT, va="top")


def _png(fig: Figure) -> bytes:
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=100, facecolor=SURFACE)
    return buf.getvalue()


def _code(airline: str | None) -> str | None:
    codes = airline_codes(airline)
    return next(iter(codes)) if len(codes) == 1 else None


def price_chart(fares: Fares) -> bytes | None:
    """도시별로 출발일마다 점 하나(그날 가장 싼 직항). 도시끼리 견주도록 세로축을 같이 쓴다."""
    if not fares.current:
        return None
    fig = Figure(figsize=(16, 12))
    axes = fig.subplots(2, 2, sharex=True, sharey=True)
    fig.subplots_adjust(left=0.07, right=0.975, top=0.755, bottom=0.05, hspace=0.24, wspace=0.07)
    today = fares.now.astimezone(KST).date()
    top = max(f.price for f in fares.current.values()) / 10_000
    used: list[str | None] = []
    for ax, (city, name) in zip(axes.flat, CITY_KO.items(), strict=True):
        fs = fares.of(city=city)
        ax.set_xlim(today - timedelta(days=2), today + timedelta(days=93))
        ax.set_ylim(0, top * 1.1)
        ax.yaxis.set_major_locator(MaxNLocator(5, integer=True))
        ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:.0f}만" if v else "0"))
        ax.xaxis.set_major_locator(mdates.MonthLocator())
        ax.xaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{mdates.num2date(v).month}월"))
        ax.tick_params(labelbottom=True)
        _axes_style(ax)
        days = len({f.depart for f in fs})
        ax.set_title(
            f"{PANEL.get(city, name)}  ·  90일 중 {days}일",
            loc="left", color=INK, fontsize=19, fontweight=BOLD, family=FONT, pad=12,
        )  # fmt: skip
        if not fs:
            ax.text(0.5, 0.5, "잡힌 가격 없음", transform=ax.transAxes, ha="center",
                    color=INK2, fontsize=17, family=FONT)  # fmt: skip
            continue
        codes = [_code(f.airline) for f in fs]
        used += codes
        ax.scatter(
            [date.fromisoformat(f.depart) for f in fs],
            [f.price / 10_000 for f in fs],
            s=95, c=[AIRLINE_COLOR.get(c, OTHER) for c in codes],
            edgecolors=SURFACE, linewidths=1.5, zorder=3,
        )  # fmt: skip
        low = min(fs, key=lambda f: (f.price, f.depart))
        x = date.fromisoformat(low.depart)
        frac = (x - today).days / 90
        ax.annotate(
            f"최저 {fmt_man(low.price)} ({md(low.depart)})",
            (x, low.price / 10_000), xytext=(0, -15), textcoords="offset points",
            ha="left" if frac < 0.2 else "right" if frac > 0.8 else "center", va="top",
            color=INK, fontsize=16, fontweight=BOLD, family=FONT, zorder=4,
        )  # fmt: skip
    _header(
        fig,
        "출발일별 가격",
        f"점 하나 = 그 출발일의 가장 싼 직항 편도 · 점이 없는 날은 가격이 안 잡힌 날 · "
        f"{fares.now.astimezone(KST):%m/%d %H시} 기준",
    )
    items = [(AIRLINE_NAMES[c][-1], color) for c, color in AIRLINE_COLOR.items() if c in used]
    if any(c not in AIRLINE_COLOR for c in used):
        items.append(("기타", OTHER))
    fig.legend(
        [Line2D([], [], marker="o", ls="", ms=11, color=c) for _, c in items],
        [n for n, _ in items],
        loc="upper left", bbox_to_anchor=(0.027, 0.868), ncols=len(items), frameon=False,
        labelcolor=INK, prop={"family": FONT, "size": 17}, handletextpad=0.2, columnspacing=1.6,
    )  # fmt: skip
    return _png(fig)


def trend_chart(fares: Fares, days: int) -> bytes | None:
    """같은 출발일 묶음의 평균 가격이 days일 전(0%)부터 어떻게 움직였는지, 도시별 선."""
    lines, short = [], []
    for city, name in CITY_KO.items():
        pts, n = fares.trend(city, timedelta(days=days))
        if pts:
            lines.append((city, name, pts, n))
        else:
            short.append(f"{name}({n}일)")
    if not lines:
        return None
    fig = Figure(figsize=(16, 9))
    ax = fig.subplots()
    fig.subplots_adjust(left=0.075, right=0.80, top=0.80, bottom=0.12)
    vals = [v for *_, pts, _ in lines for _, v in pts]
    lo, hi = min(vals), max(vals)
    pad = max((hi - lo) * 0.12, 1)
    ax.set_ylim(lo - pad, hi + pad)
    ax.yaxis.set_major_locator(MaxNLocator(6, integer=True))
    ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:+.0f}%" if round(v) else "0%"))
    ax.xaxis.set_major_locator(mdates.DayLocator(interval=max(1, days // 7), tz=KST))
    ax.xaxis.set_major_formatter(
        FuncFormatter(lambda v, _: md(mdates.num2date(v, tz=KST).date().isoformat()))
    )
    _axes_style(ax)
    ax.axhline(0, color=INK2, linewidth=1.5, dashes=(6, 4), zorder=1)
    # 선 끝 이름표: 겹치면 위아래로 벌리고 가는 선으로 잇는다
    ends = sorted(((pts[-1][1], city, name, pts, n) for city, name, pts, n in lines))
    gap = (hi - lo + 2 * pad) * 0.115
    ys: list[float] = []
    for v, *_ in ends:
        ys.append(max(v, ys[-1] + gap) if ys else v)
    shift = max(0.0, ys[-1] - (hi + pad - gap / 2))
    ys = [y - shift for y in ys]
    side = ax.get_yaxis_transform()
    x1 = max(pts[-1][0] for *_, pts, _ in lines)
    ax.set_xlim(min(pts[0][0] for *_, pts, _ in lines), x1 + timedelta(hours=days * 0.4))
    for y, (v, city, name, pts, n) in zip(ys, ends, strict=True):
        color = CITY_COLOR[city]
        # 가격은 다음에 바뀔 때까지 그대로이므로 계단선으로 그린다
        ax.step([t for t, _ in pts], [p for _, p in pts], where="post", color=color, linewidth=3)
        ax.plot([pts[-1][0]], [v], "o", ms=11, color=color, mec=SURFACE, mew=2, zorder=4)
        ax.annotate(
            "", (pts[-1][0], v), xytext=(1.022, y), textcoords=side,
            arrowprops={"arrowstyle": "-", "color": color, "lw": 1.5, "shrinkB": 7, "shrinkA": 0},
            annotation_clip=False,
        )  # fmt: skip
        ax.text(1.03, y + gap * 0.06, f"{name} {fmt_pct(v)}", transform=side, color=INK,
                fontsize=19, fontweight=BOLD, family=FONT, va="bottom")  # fmt: skip
        ax.text(1.03, y - gap * 0.06, f"출발편 {n}개 비교", transform=side, color=INK2,
                fontsize=14, family=FONT, va="top")  # fmt: skip
    _header(
        fig,
        f"최근 {days}일 가격 흐름",
        f"{days}일 전에도 지금도 가격이 있는 같은 출발일끼리 평균 비교 · {days}일 전 = 0%",
    )
    if short:
        fig.text(
            0.035, 0.03,
            f"겹치는 출발일이 {MIN_COMPARE}일보다 적어 뺀 도시: {', '.join(short)}",
            color=INK2, fontsize=15, family=FONT,
        )  # fmt: skip
    return _png(fig)
