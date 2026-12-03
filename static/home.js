/* 首页统一搜索：结果直接显示在三个入口下方 */
(function () {
  "use strict";

  const $ = (sel) => document.querySelector(sel);
  const form = $("#home-form");
  const input = $("#home-query");
  const result = $("#home-result");
  const title = $("#home-result-title");
  const meta = $("#home-result-meta");
  const status = $("#home-status");
  const quote = $("#home-quote");
  const stats = $("#home-stats");
  const candidates = $("#home-candidates");
  const chartPanel = $("#home-chart-panel");
  const tableWrap = $("#home-table-wrap");
  const tableBody = $("#home-stocks");
  const tools = $("#home-board-tools");
  const filter = $("#home-filter");

  const chart = createKlineChart(
    $("#home-chart"), document.querySelector(".home-chart-wrap"),
    $("#home-tooltip"), { scale: 10000, unit: "万手" });

  let token = 0;
  let currentSeries = [];
  let currentVolOpts = { scale: 10000, unit: "万手" };

  function show(el) { el.classList.remove("hidden"); }
  function hide(el) { el.classList.add("hidden"); }

  function num(v, digits = 2) {
    if (v === null || v === undefined || Number.isNaN(v)) return "--";
    return Number(v).toFixed(digits);
  }

  function sign(v, digits = 2, suffix = "") {
    if (v === null || v === undefined || Number.isNaN(v)) return "--";
    return (v > 0 ? "+" : "") + Number(v).toFixed(digits) + suffix;
  }

  function direction(v) {
    if (v === null || v === undefined || Number.isNaN(v)) return "";
    return v >= 0 ? "up" : "down";
  }

  function el(tag, cls, text) {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function clear(node) { while (node.firstChild) node.removeChild(node.firstChild); }

  async function getJSON(url) {
    const resp = await fetch(url);
    try {
      return await resp.json();
    } catch (e) {
      throw new Error("服务返回异常（HTTP " + resp.status + "）");
    }
  }

  function applyHomeBars() {
    const bars = parseInt($("#home-bars").value, 10) || 60;
    if (!currentSeries.length) {
      chart.setData([]);
      return;
    }
    chart.setData(currentSeries, Object.assign({}, currentVolOpts, { bars }));
  }

  function resetView() {
    hide(quote);
    hide(chartPanel);
    clear(stats);
    clear(candidates);
    hide(tableWrap);
    hide(tools);
    clear(tableBody);
    hide(status);
    currentSeries = [];
    chart.setData([]);
  }

  function renderQuote(d) {
    const q = d.quote || {};
    $("#home-name").textContent = d.name || d.code || "--";
    $("#home-code").textContent = d.code || "";
    const price = $("#home-price");
    const change = $("#home-change");
    if (q.price != null) {
      price.textContent = num(q.price);
      price.className = "price " + direction(q.change);
      change.textContent = sign(q.change, 2) + "  " + sign(q.pct, 2, "%");
      change.className = "change " + direction(q.change);
    } else {
      price.textContent = "--";
      price.className = "price";
      change.textContent = "--";
      change.className = "change";
    }

    const extra = $("#home-extra");
    clear(extra);
    if (q.price != null) {
      const items = [
        ["今开", num(q.open)],
        ["最高", num(q.high)],
        ["最低", num(q.low)],
        ["昨收", num(q.prev_close)],
        ["成交额", q.amount != null ? (q.amount / 10000).toFixed(2) + " 亿" : "--"],
        ["换手", q.turnover != null ? num(q.turnover, 2) + "%" : "--"],
        ["涨停", num(q.limit_up)],
        ["跌停", num(q.limit_down)],
      ];
      for (const [label, value] of items) {
        const span = el("span");
        span.append(label + " ");
        span.append(el("b", "", value));
        extra.append(span);
      }
    }
  }

  async function loadStock(code, myToken) {
    const d = await getJSON(
      "/api/analyze?code=" + encodeURIComponent(code) + "&bars=250");
    if (myToken !== token) return;
    if (!d.ok) throw new Error(d.error || "加载失败");

    title.textContent = d.name || code;
    const q = d.quote || {};
    meta.textContent = "个股 · " + d.code +
      (q.price != null ? " · " + num(q.price) + " " + sign(q.pct, 2, "%") : "");
    resetView();
    renderQuote(d);
    show(quote);
    show(chartPanel);
    currentSeries = d.series || [];
    currentVolOpts = { scale: 10000, unit: "万手" };
    applyHomeBars();
    result.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  function renderStats(board, stocks) {
    clear(stats);
    stats.append(el("span", "chip", "成分股 " + stocks.length + " 只"));
    if (board.pct != null) {
      stats.append(el("span", "chip " + direction(board.pct),
        "板块涨跌 " + sign(board.pct, 2, "%")));
    }
    if (board.leader_name) {
      stats.append(el("span", "chip " + direction(board.leader_pct),
        "领涨股 " + board.leader_name + " " + sign(board.leader_pct, 2, "%")));
    }
  }

  function renderTable(stocks) {
    clear(tableBody);
    stocks.forEach((s, i) => {
      const tr = el("tr", "clickable");
      tr.dataset.search = (s.code + " " + s.name).toLowerCase();
      tr.dataset.code = s.code;
      tr.title = "点击查看 " + s.name;
      tr.append(el("td", "", String(i + 1)));
      tr.append(el("td", "", s.code));
      tr.append(el("td", "", s.name));
      tr.append(el("td", "", num(s.price)));
      tr.append(el("td", direction(s.pct), sign(s.pct, 2, "%")));
      tr.append(el("td", "", s.turnover != null ? num(s.turnover, 2) + "%" : "--"));
      tr.append(el("td", "", s.amount != null ? (s.amount / 1e8).toFixed(2) + " 亿" : "--"));
      tableBody.append(tr);
    });
    filter.value = "";
    hide(tools);
    if (stocks.length >= 8) show(tools);
  }

  async function loadBoard(name, kind, myToken) {
    const [sRes, iRes] = await Promise.allSettled([
      getJSON("/api/sector?kind=" + encodeURIComponent(kind) +
        "&name=" + encodeURIComponent(name)),
      getJSON("/api/sector_index?kind=" + encodeURIComponent(kind) +
        "&name=" + encodeURIComponent(name) + "&bars=250"),
    ]);
    if (myToken !== token) return;
    if (sRes.status !== "fulfilled" || !sRes.value.ok) {
      throw new Error("板块数据加载失败");
    }

    const board = sRes.value.board || { name: name };
    const stocks = sRes.value.stocks || [];
    title.textContent = board.name || name;
    meta.textContent = "成分股 " + stocks.length + " 只";
    resetView();
    renderStats(board, stocks);
    renderTable(stocks);
    show(tableWrap);

    const idx = iRes.status === "fulfilled" ? iRes.value : null;
    if (idx && idx.ok && idx.series && idx.series.length) {
      meta.textContent = (idx.label || "板块指数") +
        " · 成分股 " + stocks.length + " 只";
      show(chartPanel);
      currentSeries = idx.series;
      currentVolOpts = { scale: 1e8, unit: "亿股" };
      applyHomeBars();
    } else if (idx && idx.note) {
      meta.textContent = idx.note;
    }
    result.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  function renderCandidates(list) {
    title.textContent = "匹配到多个板块";
    meta.textContent = "点击选择";
    clear(stats);
    clear(candidates);
    hide(quote);
    hide(chartPanel);
    hide(tableWrap);
    hide(tools);
    for (const c of list) {
      const chip = el("button", "chip chip-btn",
        c.count != null ? c.name + "（" + c.count + " 只）" : c.name);
      chip.type = "button";
      chip.addEventListener("click", () => {
        const my = token;
        loadBoard(c.name, c.kind, my).catch((err) => {
          if (my === token) {
            title.textContent = "查询失败";
            status.textContent = err.message;
            show(status);
          }
        });
      });
      candidates.append(chip);
    }
  }

  async function search(q) {
    const my = ++token;
    show(result);
    resetView();
    title.textContent = "查询中…";
    meta.textContent = q;
    status.textContent = "正在查询…";
    show(status);
    result.scrollIntoView({ behavior: "smooth", block: "start" });

    try {
      const d = await getJSON("/api/resolve?q=" + encodeURIComponent(q));
      if (my !== token) return;
      if (!d.ok) throw new Error(d.error || "没有找到");
      hide(status);
      if (d.type === "stock") {
        await loadStock(d.code, my);
      } else if (d.type === "board") {
        await loadBoard(d.name, d.kind, my);
      } else {
        renderCandidates(d.candidates || []);
      }
    } catch (err) {
      if (my !== token) return;
      title.textContent = "查询失败";
      meta.textContent = "";
      status.textContent = err.message;
      show(status);
    }
  }

  form.addEventListener("submit", (ev) => {
    ev.preventDefault();
    const q = input.value.trim();
    if (q) search(q);
  });

  $("#home-bars").addEventListener("change", applyHomeBars);

  filter.addEventListener("input", () => {
    const q = filter.value.trim().toLowerCase();
    for (const tr of tableBody.children) {
      tr.classList.toggle("hidden",
        Boolean(q) && !(tr.dataset.search || "").includes(q));
    }
  });

  tableBody.addEventListener("click", (ev) => {
    const tr = ev.target.closest("tr[data-code]");
    if (!tr) return;
    const my = token;
    loadStock(tr.dataset.code, my).catch((err) => {
      if (my === token) {
        title.textContent = "查询失败";
        status.textContent = err.message;
        show(status);
      }
    });
  });
})();
