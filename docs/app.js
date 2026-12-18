/* 일본 항공권 시세 대시보드. 서버 없이 data/*.json만 읽는다. */
(() => {
  "use strict";

  const CITIES = [
    { id: "tokyo", name: "도쿄" },
    { id: "osaka", name: "오사카" },
    { id: "fukuoka", name: "후쿠오카" },
    { id: "sapporo", name: "삿포로" },
  ];
  const AIRPORTS = {
    ICN: "인천", GMP: "김포", NRT: "나리타", HND: "하네다",
    KIX: "간사이", FUK: "후쿠오카", CTS: "신치토세",
  };
  const LEVEL = {
    cheap: { icon: "▼", text: "저렴한 편" },
    normal: { icon: "●", text: "보통" },
    expensive: { icon: "▲", text: "비싼 편" },
  };
  const ROUTE_SLOTS = ["--s-tokyo", "--s-osaka", "--s-fukuoka"]; // 한 도시 노선은 최대 3개
  const cityName = (id) => (CITIES.find((c) => c.id === id) || { name: id }).name;
  const routeName = (r) => r.split("-").map((a) => AIRPORTS[a] || a).join(" → ");
  const won = (n) => (n == null ? "-" : `${Math.round(n).toLocaleString("ko-KR")}원`);
  const man = (n) => (n / 10000).toFixed(1);
  const pct = (n) => (n == null ? "-" : `${n > 0 ? "+" : ""}${n.toFixed(0)}%`);
  const cssVar = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  const md = (iso) => { const [, m, d] = iso.split("-"); return `${+m}/${+d}`; };
  const dow = (iso) => "일월화수목금토"[new Date(`${iso}T00:00:00Z`).getUTCDay()];
  const kst = (iso) => new Date(iso).toLocaleString("ko-KR", {
    timeZone: "Asia/Seoul", month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit",
  });
  const el = (tag, attrs = {}, ...kids) => {
    const n = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) {
      if (k === "class") n.className = v;
      else if (k === "style") n.style.cssText = v;
      else n.setAttribute(k, v);
    }
    for (const k of kids) if (k != null) n.append(k);
    return n;
  };
  const fail = (id, msg) => {
    const box = document.getElementById(id);
    box.replaceChildren(el("p", { class: "error" }, msg));
  };

  async function load(name) {
    // 캐시 때문에 옛 데이터가 보이지 않도록 매번 새로 받는다
    const res = await fetch(`data/${name}?t=${Date.now()}`, { cache: "no-store" });
    if (!res.ok) throw new Error(`${name}: HTTP ${res.status}`);
    return res.json();
  }

  // ---------- 지금 가장 싼 항공권 ----------
  function levelBadge(level) {
    if (!level) return el("span", { class: "badge none" }, "판정 보류");
    const l = LEVEL[level];
    return el("span", { class: `badge ${level}` }, `${l.icon} ${l.text}`);
  }

  function renderTiles(current, generatedFor) {
    const box = document.getElementById("tiles");
    box.replaceChildren();
    for (const c of CITIES) {
      const rows = current.filter((r) => r.city === c.id);
      const tile = el("article", { class: "tile", style: `--city: var(--s-${c.id})` },
        el("div", { class: "city" }, c.name));
      if (!rows.length) {
        tile.append(el("p", { class: "meta" }, "최근 수집된 가격이 없어요."));
      } else {
        const best = rows.reduce((a, b) => (b.price_krw < a.price_krw ? b : a));
        tile.append(
          el("div", { class: "price" }, won(best.price_krw), levelBadge(best.level)),
          el("div", { class: "meta" },
            `${md(best.depart)}(${dow(best.depart)}) 출발 · ${routeName(best.route)} · ${best.airline || "항공사 미상"}`),
          el("div", { class: "refs" },
            best.monthly_avg_krw != null
              ? `${+best.depart.slice(5, 7)}월 평균 ${won(best.monthly_avg_krw)} (${pct(best.monthly_diff_pct)})`
              : `${+best.depart.slice(5, 7)}월 평균: 출발일이 적어 비교 안 함`,
            el("br"),
            best.weekly_avg_krw != null
              ? `최근 7일 평균 ${won(best.weekly_avg_krw)} (${pct(best.weekly_diff_pct)})`
              : "최근 7일 평균: 3일 이상 쌓이면 표시"),
        );
      }
      box.append(tile);
    }
    const hasYoy = current.some((r) => r.yoy_avg_krw != null);
    document.getElementById("yoy-note").textContent = hasYoy
      ? "작년 같은 시기 대비 판정도 함께 반영돼요."
      : `작년 같은 시기와의 비교는 실측 데이터가 1년 쌓이는 2027년 12월부터 표시돼요.${generatedFor ? ` (분석 기준일 ${generatedFor})` : ""}`;
  }

  // ---------- 시세 추이 ----------
  let chart;
  function trendSeries(trend, scope) {
    // scope: "all"이면 도시별(도시 내 노선 최저가), 도시 id면 그 도시의 노선별
    const days = [...new Set(trend.map((t) => t.day))].sort();
    const groups = scope === "all"
      ? CITIES.map((c) => ({ key: c.id, label: c.name, color: cssVar(`--s-${c.id}`), rows: trend.filter((t) => t.city === c.id) }))
      : [...new Set(trend.filter((t) => t.city === scope).map((t) => t.route))].sort()
        .map((r, i) => ({ key: r, label: routeName(r), color: cssVar(ROUTE_SLOTS[i % ROUTE_SLOTS.length]), rows: trend.filter((t) => t.route === r) }));
    for (const g of groups) {
      g.points = days.map((d) => {
        const rows = g.rows.filter((t) => t.day === d);
        return rows.length ? rows.reduce((a, b) => (b.min_krw < a.min_krw ? b : a)) : null;
      });
    }
    return { days, groups: groups.filter((g) => g.points.some(Boolean)) };
  }

  // 선 끝에 이름을 직접 붙인다 (범례 없이도 어떤 선인지 보이게)
  const endLabels = {
    id: "endLabels",
    afterDatasetsDraw(c) {
      const { ctx } = c;
      ctx.save();
      ctx.font = "600 12px system-ui, sans-serif";
      ctx.textBaseline = "middle";
      ctx.fillStyle = cssVar("--ink");
      const placed = [];
      c.data.datasets.forEach((ds, i) => {
        const meta = c.getDatasetMeta(i);
        if (meta.hidden) return;
        let idx = ds.data.length - 1;
        while (idx >= 0 && ds.data[idx] == null) idx--;
        if (idx < 0) return;
        const pt = meta.data[idx];
        let y = pt.y;
        for (const p of placed) if (Math.abs(p - y) < 14) y = p + 14;
        placed.push(y);
        ctx.fillText(ds.label, pt.x + 8, y);
      });
      ctx.restore();
    },
  };

  function renderTrend(trend, scope) {
    const { days, groups } = trendSeries(trend, scope);
    const grid = cssVar("--grid"), ink2 = cssVar("--ink-2");
    const data = {
      labels: days.map(md),
      datasets: groups.map((g) => ({
        label: g.label,
        data: g.points.map((p) => (p ? p.min_krw : null)),
        meta: g.points,
        borderColor: g.color,
        backgroundColor: g.color,
        borderWidth: 2,
        pointRadius: days.length > 30 ? 0 : 4,
        pointHoverRadius: 6,
        pointBorderColor: cssVar("--surface"),
        pointBorderWidth: 2,
        spanGaps: true,
        tension: 0,
      })),
    };
    const options = {
      maintainAspectRatio: false,
      animation: false,
      layout: { padding: { right: 72 } },
      interaction: { mode: "index", intersect: false },
      scales: {
        x: { grid: { display: false }, border: { color: cssVar("--axis") }, ticks: { color: ink2, maxRotation: 0, autoSkipPadding: 16 } },
        y: {
          grid: { color: grid }, border: { display: false },
          ticks: { color: ink2, callback: (v) => `${man(v)}만` },
        },
      },
      plugins: {
        legend: { display: groups.length > 1, position: "top", align: "start", labels: { color: ink2, boxWidth: 12, boxHeight: 2 } },
        tooltip: {
          callbacks: {
            title: (items) => `${days[items[0].dataIndex]} 수집`,
            label: (item) => {
              const p = item.dataset.meta[item.dataIndex];
              if (!p) return `${item.dataset.label}: -`;
              return `${item.dataset.label} ${won(p.min_krw)} · ${md(p.min_date)} 출발 · ${p.route}`;
            },
          },
        },
      },
    };
    if (chart) chart.destroy();
    chart = new Chart(document.getElementById("trend-chart"), { type: "line", data, options, plugins: [endLabels] });

    const head = el("tr", {}, el("th", {}, "수집일"), ...groups.map((g) => el("th", {}, g.label)));
    const body = days.map((d, i) => el("tr", {}, el("td", {}, d),
      ...groups.map((g) => el("td", {}, g.points[i] ? `${won(g.points[i].min_krw)} (${md(g.points[i].min_date)})` : "-"))));
    document.getElementById("trend-table").replaceChildren(
      el("table", {}, el("thead", {}, head), el("tbody", {}, ...body)));
  }

  // ---------- 출발일 달력 ----------
  function levelClass(diff) {
    if (diff == null) return "lv-na";
    if (diff <= -20) return "lv-c2";
    if (diff <= -10) return "lv-c1";
    if (diff < 10) return "lv-0";
    if (diff < 20) return "lv-e1";
    return "lv-e2";
  }

  function showDetail(r) {
    const box = document.getElementById("cal-detail");
    const deal = r.deal.length ? " · ★ 특가 알림 조건 충족" : "";
    box.replaceChildren(
      el("strong", {}, `${r.depart}(${dow(r.depart)}) ${routeName(r.route)} ${won(r.price_krw)}`),
      levelBadge(r.level),
      el("br"),
      `${r.airline || "항공사 미상"} · ${r.stops === 0 ? "직항" : r.stops == null ? "경유 정보 없음" : `경유 ${r.stops}회`}`,
      ` · 월 평균 ${won(r.monthly_avg_krw)} (${pct(r.monthly_diff_pct)})`,
      ` · 최근 7일 평균 ${won(r.weekly_avg_krw)} (${pct(r.weekly_diff_pct)})`,
      r.yoy_avg_krw != null ? ` · ${r.yoy_label} ${won(r.yoy_avg_krw)} (${pct(r.yoy_diff_pct)})` : "",
      deal,
    );
  }

  function renderCalendar(current, route) {
    const rows = current.filter((r) => r.route === route);
    const byDate = new Map(rows.map((r) => [r.depart, r]));
    const months = [...new Set(rows.map((r) => r.depart.slice(0, 7)))].sort();
    const box = document.getElementById("calendars");
    box.replaceChildren();
    if (!rows.length) {
      box.append(el("p", { class: "hint" }, "이 노선은 최근 수집된 가격이 없어요."));
      return;
    }
    let selected;
    for (const ym of months) {
      const [y, m] = ym.split("-").map(Number);
      const first = new Date(Date.UTC(y, m - 1, 1)).getUTCDay();
      const last = new Date(Date.UTC(y, m, 0)).getUTCDate();
      const grid = el("div", { class: "cal-grid" }, ..."일월화수목금토".split("").map((d) => el("div", { class: "dow" }, d)));
      for (let i = 0; i < first; i++) grid.append(el("div", { class: "day empty" }));
      for (let d = 1; d <= last; d++) {
        const iso = `${ym}-${String(d).padStart(2, "0")}`;
        const r = byDate.get(iso);
        if (!r) {
          grid.append(el("div", { class: "day empty" }, el("span", { class: "d" }, String(d))));
          continue;
        }
        const cell = el("button", {
          type: "button",
          class: `day has ${levelClass(r.monthly_diff_pct)}`,
          "aria-label": `${m}월 ${d}일 ${won(r.price_krw)}${r.deal.length ? ", 특가" : ""}`,
        }, el("span", { class: "d" }, `${d}${r.deal.length ? " ★" : ""}`), el("span", { class: "p" }, man(r.price_krw)));
        const pick = () => {
          if (selected) selected.classList.remove("sel");
          selected = cell;
          cell.classList.add("sel");
          showDetail(r);
        };
        cell.addEventListener("mouseenter", () => showDetail(r));
        cell.addEventListener("focus", pick);
        cell.addEventListener("click", pick);
        grid.append(cell);
      }
      box.append(el("div", { class: "cal" }, el("h3", {}, `${y}년 ${m}월`), grid));
    }
  }

  // ---------- 월별 요약 ----------
  function renderMonths(months) {
    if (!months.length) return fail("months", "아직 요약할 데이터가 없어요.");
    const verdict = (v) => (v ? `${LEVEL[v].icon} ${LEVEL[v].text}` : "기준 없음");
    const head = el("tr", {}, ...["노선", "출발 월", "출발일 수", "평균가", "최저가", "최저가 날짜", "작년", "재작년", "작년 대비"]
      .map((h, i) => el("th", { class: i < 2 ? "l" : "" }, h)));
    const order = (m) => CITIES.findIndex((c) => c.id === m.city);
    const sorted = [...months].sort((a, b) => order(a) - order(b) || a.route.localeCompare(b.route) || a.month.localeCompare(b.month));
    const body = sorted.map((m) => el("tr", {},
      el("td", { class: "l" }, el("span", { class: "dot", style: `--city: var(--s-${m.city})` }), `${cityName(m.city)} ${m.route}`),
      el("td", { class: "l" }, m.month),
      el("td", {}, String(m.dates)),
      el("td", {}, won(m.avg_krw)),
      el("td", {}, won(m.min_krw)),
      el("td", {}, md(m.min_date)),
      el("td", {}, won(m.last_year_krw)),
      el("td", {}, won(m.two_years_ago_krw)),
      el("td", {}, verdict(m.verdict))));
    document.getElementById("months").replaceChildren(el("table", {}, el("thead", {}, head), el("tbody", {}, ...body)));
  }

  // ---------- 알림 ----------
  function renderAlerts(log) {
    const list = document.getElementById("alerts");
    const items = ((log && log.alerts) || []).slice(-30).reverse();
    if (!items.length) {
      list.replaceChildren(el("li", {}, el("span", { class: "hint" }, "아직 보낸 특가 알림이 없어요.")));
      return;
    }
    list.replaceChildren(...items.map((a) => el("li", {},
      el("span", { class: "when" }, kst(a.sent_at)),
      el("span", {}, el("span", { class: "dot", style: `--city: var(--s-${a.city})` }), `${cityName(a.city)} ${routeName(a.route)}`),
      el("span", {}, `${md(a.depart)}(${dow(a.depart)}) 출발`),
      el("strong", {}, won(a.price_krw)),
      a.drop_pct != null ? el("span", { class: "drop" }, `▼ ${a.drop_pct.toFixed(0)}%`) : null,
      a.reference_label ? el("span", { class: "hint" }, `${a.reference_label} ${won(a.reference_krw)} 대비`) : null)));
  }

  // ---------- 시작 ----------
  async function main() {
    const [analysis, log, runs] = await Promise.allSettled([load("analysis.json"), load("alert_log.json"), load("runs.json")]);

    const lastRun = runs.status === "fulfilled" && runs.value.runs && runs.value.runs.slice(-1)[0];
    document.getElementById("updated").textContent = lastRun
      ? `마지막 수집 ${kst(lastRun.finished_at || lastRun.started_at)} (한국 시간)`
      : "수집 기록을 불러오지 못했어요.";

    if (analysis.status !== "fulfilled") {
      const msg = `분석 데이터를 불러오지 못했어요. 다음 수집(6시간 간격) 뒤에 다시 확인해 주세요. (${analysis.reason.message})`;
      ["tiles", "calendars", "months", "trend-table"].forEach((id) => fail(id, msg));
    } else {
      const a = analysis.value;
      const current = a.current || [];
      const trend = a.trend || [];
      renderTiles(current, a.generated_for);
      renderMonths(a.months || []);

      const scope = document.getElementById("trend-scope");
      scope.replaceChildren(el("option", { value: "all" }, "도시별 최저가"),
        ...CITIES.map((c) => el("option", { value: c.id }, `${c.name} 노선별`)));
      const drawTrend = () => (trend.length ? renderTrend(trend, scope.value) : fail("trend-table", "아직 추이 데이터가 없어요."));
      scope.addEventListener("change", drawTrend);
      drawTrend();

      const routes = [...new Set(current.map((r) => r.route))]
        .sort((x, y) => CITIES.findIndex((c) => current.find((r) => r.route === x).city === c.id)
          - CITIES.findIndex((c) => current.find((r) => r.route === y).city === c.id) || x.localeCompare(y));
      const sel = document.getElementById("cal-route");
      sel.replaceChildren(...routes.map((r) => el("option", { value: r },
        `${cityName(current.find((x) => x.route === r).city)} · ${routeName(r)}`)));
      const drawCal = () => renderCalendar(current, sel.value);
      sel.addEventListener("change", drawCal);
      if (routes.length) drawCal(); else fail("calendars", "최근 수집된 가격이 없어요.");

      // 다크 모드 전환 시 차트 색을 다시 칠한다
      matchMedia("(prefers-color-scheme: dark)").addEventListener("change", drawTrend);
    }

    renderAlerts(log.status === "fulfilled" ? log.value : null);
  }

  main();
})();
