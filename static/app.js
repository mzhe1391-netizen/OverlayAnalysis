/* 量价看盘 前端逻辑 */
(function () {
  "use strict";

  const $ = (sel) => document.querySelector(sel);
  const form = $("#search-form");
  const codeInput = $("#code");
  const modeSel = $("#mode");
  const boardList = $("#board-list");
  const btn = form ? form.querySelector("button") : null;

  const els = {
    hint: $("#hint"),
    loading: $("#loading"),
    error: $("#error"),
    result: $("#result"),
    name: $("#stock-name"),
    code: $("#stock-code"),
    price: $("#price"),
    change: $("#change"),
    quoteExtra: $("#quote-extra"),
    quoteError: $("#quote-error"),
    canvas: $("#chart"),
    tooltip: $("#tooltip"),
    chartWrap: document.querySelector(".chart-wrap"),
    sectorResult: $("#sector-result"),
    sectorTitle: $("#sector-title"),
    sectorMeta: $("#sector-meta"),
    sectorStats: $("#sector-stats"),
    sectorCandidates: $("#sector-candidates"),
    sectorTools: $("#sector-tools"),
    sectorFilter: $("#sector-filter"),
    sectorStocks: $("#sector-stocks"),
    sectorChartBlock: $("#sector-chart-block"),
    sectorChartMeta: $("#sector-chart-meta"),
    sectorCanvas: $("#sector-chart"),
    sectorTooltip: $("#sector-tooltip"),
    sectorChartWrap: document.querySelector(".sector-chart-wrap"),
  };

  const boardNamesByKind = {};
  let sectorChartToken = 0;

  const sideEls = {
    view: $("#side-view"),
    name: $("#side-name"),
    meta: $("#side-meta"),
    body: $("#sidebar-body"),
    tabs: Array.from(document.querySelectorAll(".side-tab")),
    canvas: $("#side-chart"),
    tooltip: $("#side-tooltip"),
    wrap: document.querySelector("#side-view > .chart-wrap, #side-view > .panel .chart-wrap"),
    stockBlock: $("#side-stock-block"),
    stockName: $("#side-stock-name"),
    stockMeta: $("#side-stock-meta"),
    stockCanvas: $("#side-stock-chart"),
    stockTooltip: $("#side-stock-tooltip"),
    stockWrap: document.querySelector("#side-stock-block .chart-wrap"),
    boardBars: $("#side-bars"),
    stockBars: $("#side-stock-bars"),
    mergeBlock: $("#side-merge-block"),
    mergeName: $("#side-merge-name"),
    mergeCanvas: $("#side-merge-chart"),
    mergeWrap: document.querySelector("#side-merge-block .chart-wrap"),
    mergeBars: $("#side-merge-bars"),
    strongPanel: $("#strong-stocks-panel"),
    strongTitle: $("#strong-stocks-title"),
    strongMeta: $("#strong-stocks-meta"),
    strongStart: $("#strong-stocks-start"),
    strongEnd: $("#strong-stocks-end"),
    strongBody: $("#strong-stocks-body"),
  };
  const mainStockPanel = $("#stock-panel");
  const mainStockTitle = $("#stock-chart-title");
  let sideStocks = [];
  let sideStockListVisible = false;
  let lastSectorStocks = [];
  let sideKind = "concept";
  let sideBoards = [];
  let sideBoardName = null;
  let sideStockCode = null;
  let sideToken = 0;
  let sideStockToken = 0;
  let sideViewTarget = null;   // "board"
  let sideBoardSeries = [];
  let sideStockSeries = [];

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

  async function runSearch(explicitCode) {
    const code = (explicitCode ||
      (codeInput ? codeInput.value : "") || "").trim();
    if (!code) return;

    hide(els.error);
    hide(els.hint);
    hide(els.result);
    hide(els.sectorResult);
    hide(sideEls.view);
    show(els.loading);
    if (btn) btn.disabled = true;

    try {
      const qs = new URLSearchParams({ code, bars: "250" });
      const resp = await fetch("/api/analyze?" + qs.toString());
      let data;
      try {
        data = await resp.json();
      } catch (e) {
        throw new Error("服务返回异常（HTTP " + resp.status + "）");
      }
      if (!data.ok) throw new Error(data.error || "查询失败");
      render(data);
      hide(els.loading);
      show(els.result);
    } catch (err) {
      hide(els.loading);
      els.error.textContent = "查询失败：" + err.message;
      show(els.error);
      show(els.hint);
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  function render(data) {
    const q = data.quote;

    els.name.textContent = data.name || (q && q.name) || "未知";
    els.code.textContent = data.code;

    if (q) {
      els.price.textContent = num(q.price);
      els.price.className = "price " + direction(q.change);
      els.change.textContent = sign(q.change, 2) + "  " + sign(q.pct, 2, "%");
      els.change.className = "change " + direction(q.change);

      clear(els.quoteExtra);
      const items = [
        ["今开", num(q.open), direction((q.open - q.prev_close))],
        ["最高", num(q.high), direction(q.high - q.prev_close)],
        ["最低", num(q.low), direction(q.low - q.prev_close)],
        ["昨收", num(q.prev_close), ""],
        ["成交额", q.amount != null ? (q.amount / 10000).toFixed(2) + " 亿" : "--", ""],
        ["换手", q.turnover != null ? num(q.turnover, 2) + "%" : "--", ""],
        ["涨停", num(q.limit_up), ""],
        ["跌停", num(q.limit_down), ""],
      ];
      for (const [label, value, dir] of items) {
        const span = el("span");
        span.append(label + " ");
        const b = el("b", dir, value);
        span.append(b);
        els.quoteExtra.append(span);
      }
      hide(els.quoteError);
    } else {
      els.price.textContent = "--";
      els.price.className = "price";
      els.change.textContent = "--";
      els.change.className = "change";
      clear(els.quoteExtra);
      els.quoteError.textContent = "实时报价获取失败：" + (data.quote_error || "未知原因");
      show(els.quoteError);
    }

    stockChart.setData(data.series || [], { bars: 60 });
  }

  // ---------- 图表（组件见 chart.js） ----------
  const stockChart = createKlineChart(els.canvas, els.chartWrap, els.tooltip,
    { scale: 10000, unit: "万手" });
  const sectorChart = createKlineChart(els.sectorCanvas, els.sectorChartWrap,
    els.sectorTooltip, { scale: 1e8, unit: "亿股" });
  const sideChart = createKlineChart(sideEls.canvas, sideEls.wrap,
    sideEls.tooltip, { scale: 10000, unit: "万手" });
  const sideStockChart = createKlineChart(sideEls.stockCanvas, sideEls.stockWrap,
    sideEls.stockTooltip, { scale: 10000, unit: "万手" });
  const mergeChart = createDualKlineChart(sideEls.mergeCanvas, sideEls.mergeWrap);

  // ---------- 板块 ----------
  function isBoardMode() {
    return modeSel.value !== "stock";
  }

  function onModeChange() {
    const board = isBoardMode();
    if (board) {
      codeInput.placeholder = modeSel.value === "industry"
        ? "行业板块，如 半导体" : "概念板块，如 华为汽车";
      codeInput.setAttribute("list", "board-list");
      loadBoardNames(modeSel.value);
    } else {
      codeInput.placeholder = "股票名称或代码";
      codeInput.removeAttribute("list");
    }
    codeInput.value = "";
    hide(els.result);
    hide(els.sectorResult);
    hide(els.sectorChartBlock);
    hide(els.error);
    hide(els.loading);
    show(els.hint);
  }

  async function loadBoardNames(kind) {
    if (boardNamesByKind[kind]) {
      fillBoardList(boardNamesByKind[kind]);
      return;
    }
    try {
      const resp = await fetch("/api/sectors?kind=" + encodeURIComponent(kind));
      const data = await resp.json();
      if (!data.ok) return;
      boardNamesByKind[kind] = (data.boards || []).map((b) => b.name);
      fillBoardList(boardNamesByKind[kind]);
    } catch (e) { /* 提示列表失败不影响手动查询 */ }
  }

  function fillBoardList(names) {
    clear(boardList);
    for (const name of names) {
      const opt = document.createElement("option");
      opt.value = name;
      boardList.append(opt);
    }
  }

  async function runSectorSearch(explicitName, explicitKind) {
    const name = (explicitName ||
      (codeInput ? codeInput.value : "") || "").trim();
    if (!name) return;
    const kind = explicitKind || (modeSel ? modeSel.value : "industry");

    hide(els.error);
    hide(els.hint);
    hide(els.result);
    hide(els.sectorResult);
    hide(els.sectorChartBlock);
    hide(sideEls.view);
    sectorChart.setData([]);
    sectorChartToken++;
    show(els.loading);
    if (btn) btn.disabled = true;

    try {
      const qs = new URLSearchParams({ kind, name });
      const resp = await fetch("/api/sector?" + qs.toString());
      let data;
      try {
        data = await resp.json();
      } catch (e) {
        throw new Error("服务返回异常（HTTP " + resp.status + "）");
      }
      if (!data.ok) throw new Error(data.error || "查询失败");
      hide(els.loading);
      show(els.sectorResult);
      if (!data.board) renderSectorCandidates(data.candidates || [], kind);
      else renderSector(data);
    } catch (err) {
      hide(els.loading);
      els.error.textContent = "查询失败：" + err.message;
      show(els.error);
      show(els.hint);
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  async function resolveAndRun(query) {
    hide(els.error);
    hide(els.hint);
    hide(els.result);
    hide(els.sectorResult);
    hide(sideEls.view);
    show(els.loading);
    try {
      const resp = await fetch("/api/resolve?q=" + encodeURIComponent(query));
      let d;
      try {
        d = await resp.json();
      } catch (e) {
        throw new Error("服务返回异常（HTTP " + resp.status + "）");
      }
      hide(els.loading);
      if (!d.ok) throw new Error(d.error || "没有找到");
      if (d.type === "stock") {
        runSearch(d.code);
      } else if (d.type === "board") {
        runSectorSearch(d.name, d.kind);
      } else {
        show(els.sectorResult);
        renderSectorCandidates(d.candidates || []);
      }
    } catch (err) {
      hide(els.loading);
      els.error.textContent = "查询失败：" + err.message;
      show(els.error);
      show(els.hint);
    }
  }

  function boardSourceLabel(b) {
    if (b.source === "sw") return b.level ? "申万" + b.level : "申万行业";
    if (b.source === "ths") return b.kind === "concept" ? "同花顺概念" : "同花顺行业";
    return b.kind === "concept" ? "新浪概念" : "新浪行业";
  }

  async function loadSectorChart(kind, name) {
    const token = ++sectorChartToken;
    show(els.sectorChartBlock);
    els.sectorChartMeta.textContent = "加载中…";
    sectorChart.setData([]);
    try {
      const qs = new URLSearchParams({ kind, name, bars: "250" });
      const resp = await fetch("/api/sector_index?" + qs.toString());
      const data = await resp.json();
      if (token !== sectorChartToken) return;
      if (!data.ok) throw new Error(data.error || "加载失败");
      if (!data.series || !data.series.length) {
        els.sectorChartMeta.textContent = data.note || "暂无官方K线数据";
        return;
      }
      sectorChart.setData(data.series, { bars: 60 });
      els.sectorChartMeta.textContent =
        (data.label || "官方指数") + " · 可拖动时间轴查看历史";
    } catch (err) {
      if (token === sectorChartToken) {
        els.sectorChartMeta.textContent = "板块K线加载失败：" + err.message;
      }
    }
  }

  function renderSectorCandidates(candidates, kind) {
    els.sectorTitle.textContent = "匹配到多个板块";
    els.sectorMeta.textContent = "点击选择";
    clear(els.sectorStats);
    clear(els.sectorStocks);
    hide(els.sectorTools);
    hide(els.sectorChartBlock);
    sectorChart.setData([]);
    sectorChartToken++;
    els.sectorFilter.value = "";
    clear(els.sectorCandidates);
    for (const c of candidates) {
      const text = c.count != null ? c.name + "（" + c.count + " 只）" : c.name;
      const chip = el("button", "chip chip-btn", text);
      chip.type = "button";
      chip.addEventListener("click", () => {
        if (codeInput) codeInput.value = c.name;
        runSectorSearch(c.name, c.kind || kind);
      });
      els.sectorCandidates.append(chip);
    }
  }

  function renderSector(data) {
    const b = data.board;
    const stocks = data.stocks || [];
    lastSectorStocks = stocks.filter((s) => s.code)
      .map((s) => ({ code: s.code, name: s.name }));
    els.sectorTitle.textContent = b.name;
    els.sectorMeta.textContent =
      boardSourceLabel(b) + " · 成分股 " + b.count + " 只";

    clear(els.sectorCandidates);
    clear(els.sectorStats);
    const stats = [["成分股", b.count + " 只", ""]];
    if (b.pct != null) {
      stats.unshift(["板块涨跌", sign(b.pct, 2, "%"), direction(b.pct)]);
    }
    if (b.leader_name) {
      stats.push(["领涨股",
        b.leader_name + " " + sign(b.leader_pct, 2, "%"), direction(b.leader_pct)]);
    }
    for (const [label, value, dir] of stats) {
      els.sectorStats.append(el("span", "chip " + dir, label + " " + value));
    }

    clear(els.sectorStocks);
    if (!stocks.length) {
      const tr = el("tr");
      const td = el("td", "", "没有取到成分股");
      td.colSpan = 7;
      tr.append(td);
      els.sectorStocks.append(tr);
    } else {
      stocks.forEach((s, i) => {
        const tr = el("tr", "clickable");
        tr.dataset.code = s.code;
        tr.dataset.search = (s.code + " " + s.name).toLowerCase();
        tr.title = "点击查看 " + s.name + " 的量价分析";
        tr.append(el("td", "", String(i + 1)));
        tr.append(el("td", "", s.code));
        tr.append(el("td", "", s.name));
        tr.append(el("td", "", num(s.price)));
        tr.append(el("td", direction(s.pct), sign(s.pct, 2, "%")));
        tr.append(el("td", "", s.turnover != null ? num(s.turnover, 2) + "%" : "--"));
        tr.append(el("td", "", s.amount != null ? (s.amount / 1e8).toFixed(2) + " 亿" : "--"));
        els.sectorStocks.append(tr);
      });
    }

    els.sectorFilter.value = "";
    els.sectorTools.classList.toggle("hidden", stocks.length < 8);
    loadSectorChart(b.kind || (modeSel ? modeSel.value : ""), b.name);
  }

  function applySectorFilter() {
    const q = els.sectorFilter.value.trim().toLowerCase();
    for (const tr of els.sectorStocks.children) {
      if (!tr.dataset.search) continue;
      tr.classList.toggle("hidden", Boolean(q) && !tr.dataset.search.includes(q));
    }
  }

  // ---------- 板块侧边栏 ----------
  async function getSideJSON(url) {
    const resp = await fetch(url);
    try {
      return await resp.json();
    } catch (e) {
      throw new Error("服务返回异常（HTTP " + resp.status + "）");
    }
  }

  function showSidebarView() {
    hide(els.hint);
    hide(els.loading);
    hide(els.error);
    hide(els.result);
    hide(els.sectorResult);
    show(sideEls.view);
  }

  function sidebarLoading(text) {
    clear(sideEls.body);
    sideEls.body.append(el("div", "sidebar-loading", text));
  }

  function sidebarEmpty(text) {
    clear(sideEls.body);
    sideEls.body.append(el("div", "sidebar-empty", text));
  }

  async function loadSideBoards() {
    sidebarLoading("加载中…");
    try {
      const d = await getSideJSON(
        "/api/sectors?kind=" + encodeURIComponent(sideKind));
      if (!d.ok) throw new Error(d.error || "加载失败");
      sideBoards = d.boards || [];
      renderSideBoards();
    } catch (err) {
      sidebarEmpty("加载失败：" + err.message);
    }
  }

  function markActiveBoard(name) {
    for (const item of sideEls.body.querySelectorAll(".board-item")) {
      item.classList.toggle("active", item.dataset.name === name);
    }
  }

  function hideStrongStocks() {
    sideEls.strongPanel.classList.add("hidden");
    clear(sideEls.strongBody);
  }

  async function loadStrongStocks(name) {
    sideEls.strongPanel.classList.remove("hidden");
    sideEls.strongTitle.textContent = name + " · 强于板块的个股";
    const startVal = (sideEls.strongStart?.value || "").trim();
    const endVal = (sideEls.strongEnd?.value || "").trim();
    sideEls.strongMeta.textContent = (startVal || endVal)
      ? "计算中…（个股与板块按所选区间比较）"
      : "计算中…（个股20日收益 − 板块20日收益 > 0）";
    clear(sideEls.strongBody);
    sideEls.strongBody.append(el("div", "sidebar-loading", "计算中…"));
    try {
      let url = "/api/sector_relative_stocks?kind=" + encodeURIComponent(sideKind) +
        "&name=" + encodeURIComponent(name);
      if (startVal) url += "&start=" + encodeURIComponent(startVal);
      if (endVal) url += "&end=" + encodeURIComponent(endVal);
      const d = await getSideJSON(url);
      if (!d.ok) throw new Error(d.error || "加载失败");
      renderStrongStocks(d.board || name, d);
    } catch (err) {
      sideEls.strongMeta.textContent = "";
      clear(sideEls.strongBody);
      sideEls.strongBody.append(el("div", "strength-empty", "加载失败：" + err.message));
    }
  }

  function renderStrongStocks(name, d) {
    clear(sideEls.strongBody);
    const strong = d.strong || [];
    sideEls.strongTitle.textContent = name + " · 强于板块的个股";
    sideEls.strongMeta.textContent = d.criterion + " · 已计算 "
      + (d.computed == null ? "-" : d.computed) + " 只"
      + (d.note ? " · " + d.note : "");
    if (!strong.length) {
      sideEls.strongBody.append(el("div", "strength-empty", "当前没有强于板块的个股"));
      return;
    }
    for (const s of strong) {
      const row = el("button", "strength-row");
      row.type = "button";
      const main = el("span", "strength-main");
      main.append(el("span", "strength-name", s.name || s.code));
      main.append(el("span", "strength-sub", s.code));
      row.append(main);
      row.append(el("span", "strength-metric", num(s.price)));
      row.append(el("span", "strength-metric " + direction(s.pct),
        sign(s.pct, 2, "%")));
      if (d.mode === "range") {
        row.append(el("span", "strength-metric " + ((s.excess || 0) >= 0 ? "up" : "down"),
          "区间 " + sign(s.excess * 100, 1, "%")));
      } else {
        row.append(el("span", "strength-metric up",
          "20日 " + sign(s.excess20 * 100, 1, "%")));
      }
      row.addEventListener("click", () => selectSideStock(s.code));
      sideEls.strongBody.append(row);
    }
  }

  const todayStr = new Date().toISOString().slice(0, 10);
  [sideEls.strongStart, sideEls.strongEnd].forEach((inp) => {
    if (!inp) return;
    inp.max = todayStr;
    inp.addEventListener("change", () => {
      if (sideBoardName) loadStrongStocks(sideBoardName);
    });
  });

  function renderSideBoards() {
    hideStrongStocks();
    sideStockListVisible = false;
    sideStocks = [];
    clear(sideEls.body);
    sideEls.body.append(el("div", "side-title",
      (sideKind === "industry" ? "行业板块" : "概念板块") + "（" + sideBoards.length + "）"));
    if (!sideBoards.length) {
      sidebarEmpty("没有板块数据");
      return;
    }
    for (const board of sideBoards) {
      const item = el("button", "board-item");
      item.type = "button";
      item.dataset.name = board.name;
      if (board.name === sideBoardName) item.classList.add("active");
      item.append(el("span", "", board.name));
      if (board.count != null) {
        item.append(el("span", "board-count", board.count + "只"));
      }
      item.addEventListener("click", () => selectSideBoard(board.name, false));
      item.addEventListener("dblclick", () => selectSideBoard(board.name, true));
      sideEls.body.append(item);
    }
  }

  function applySideBars() {
    const bars = parseInt(sideEls.boardBars.value, 10) || 60;
    if (!sideBoardSeries.length) {
      sideChart.setData([]);
      return;
    }
    sideChart.setData(sideBoardSeries, { scale: 1e8, unit: "亿股", bars });
  }

  function applySideStockBars() {
    const bars = parseInt(sideEls.stockBars.value, 10) || 60;
    if (!sideStockSeries.length) {
      sideStockChart.setData([]);
      return;
    }
    sideStockChart.setData(sideStockSeries,
      { scale: 10000, unit: "万手", bars });
  }

  function updateMergeChart() {
    if (!sideBoardSeries.length || !sideStockSeries.length) {
      sideEls.mergeBlock.classList.add("hidden");
      mergeChart.setData(null);
      return;
    }
    const stockName = sideEls.stockName.textContent || sideStockCode || "";
    sideEls.mergeName.textContent = sideBoardName + " × " + stockName;
    sideEls.mergeBlock.classList.remove("hidden");
    mergeChart.setData({
      top: sideBoardSeries,
      bottom: sideStockSeries,
      topLabel: sideBoardName,
      bottomLabel: stockName,
      limit: parseInt(sideEls.mergeBars.value, 10) || 60,
    });
  }

  function hideSideStock() {
    sideStockToken++;
    sideStockSeries = [];
    sideEls.stockBlock.classList.add("hidden");
    sideEls.stockName.textContent = "--";
    sideEls.stockMeta.textContent = "";
    sideStockChart.setData([]);
    sideEls.mergeBlock.classList.add("hidden");
    mergeChart.setData(null);
  }

  async function selectSideBoard(name, openStocks) {
    const changed = name !== sideBoardName;
    if (changed) hideStrongStocks();
    sideBoardName = name;
    sideStockCode = null;
    hideSideStock();
    markActiveBoard(name);
    const needChart = changed || openStocks ||
      sideViewTarget !== "board" ||
      sideEls.view.classList.contains("hidden");
    if (needChart) await showBoardChart(name);
    if (openStocks) await showSideStocks(name);
  }

  async function showBoardChart(name) {
    const kind = sideKind;
    const token = ++sideToken;
    sideViewTarget = "board";
    showSidebarView();
    sideEls.name.textContent = name;
    sideEls.meta.textContent = "加载中…";
    sideBoardSeries = [];
    sideChart.setData([]);
    try {
      const d = await getSideJSON(
        "/api/sector_index?kind=" + encodeURIComponent(kind) +
        "&name=" + encodeURIComponent(name) + "&bars=250");
      if (token !== sideToken) return;
      if (!d.ok) throw new Error(d.error || "加载失败");
      sideEls.name.textContent = d.board || name;
      sideEls.meta.textContent = (d.label || "板块指数") +
        " · " + (kind === "industry" ? "行业" : "概念");
      if (!d.series || !d.series.length) {
        sideEls.meta.textContent = d.note || "暂无K线数据";
        sideChart.setData([]);
        return;
      }
      sideBoardSeries = d.series;
      applySideBars();
      updateMergeChart();
    } catch (err) {
      if (token === sideToken) sideEls.meta.textContent = "加载失败：" + err.message;
    }
  }

  async function showSideStocks(name) {
    sidebarLoading("加载成分股…");
    try {
      const d = await getSideJSON(
        "/api/sector?kind=" + encodeURIComponent(sideKind) +
        "&name=" + encodeURIComponent(name));
      if (!d.ok) throw new Error(d.error || "加载失败");
      renderSideStocks(d.board || { name }, d.stocks || []);
      loadStrongStocks(name);
    } catch (err) {
      sidebarEmpty("加载失败：" + err.message);
    }
  }

  function renderSideStocks(board, stocks) {
    sideStocks = stocks.filter((s) => s.code)
      .map((s) => ({ code: s.code, name: s.name }));
    sideStockListVisible = true;
    clear(sideEls.body);
    const head = el("div", "side-title");
    head.append(el("span", "", (board.name || sideBoardName) + " 成分股"));
    const back = el("button", "side-back", "← 返回板块");
    back.type = "button";
    back.addEventListener("click", () => {
      hideSideStock();
      renderSideBoards();
    });
    head.append(back);
    sideEls.body.append(head);

    const indexItem = el("button", "stock-item");
    indexItem.type = "button";
    indexItem.dataset.code = "";
    indexItem.append(el("span", "", "板块指数"));
    indexItem.append(el("span", "board-count", "不选个股"));
    if (!sideStockCode) indexItem.classList.add("active");
    indexItem.addEventListener("click", () => {
      sideStockCode = null;
      markActiveStock("");
      hideSideStock();
      if (sideViewTarget !== "board" ||
          sideEls.view.classList.contains("hidden")) {
        showBoardChart(sideBoardName);
      }
    });
    sideEls.body.append(indexItem);

    for (const s of stocks) {
      const item = el("button", "stock-item");
      item.type = "button";
      item.dataset.code = s.code;
      if (s.code === sideStockCode) item.classList.add("active");
      item.append(el("span", "", s.name));
      item.append(el("span", "board-count", s.code));
      item.addEventListener("click", () => selectSideStock(s.code));
      sideEls.body.append(item);
    }
  }

  function markActiveStock(code) {
    for (const item of sideEls.body.querySelectorAll(".stock-item")) {
      item.classList.toggle("active", (item.dataset.code || "") === code);
    }
    const active = sideEls.body.querySelector(".stock-item.active");
    if (active && active.scrollIntoView) {
      active.scrollIntoView({ block: "nearest" });
    }
  }

  async function selectSideStock(code) {
    sideStockCode = code;
    markActiveStock(code);
    const token = ++sideStockToken;
    showSidebarView();
    sideEls.stockBlock.classList.remove("hidden");
    sideEls.stockName.textContent = "加载中…";
    sideEls.stockMeta.textContent = "";
    sideStockSeries = [];
    sideStockChart.setData([]);
    try {
      const d = await getSideJSON(
        "/api/analyze?code=" + encodeURIComponent(code) + "&bars=250");
      if (token !== sideStockToken) return;
      if (!d.ok) throw new Error(d.error || "加载失败");
      sideEls.stockName.textContent = d.name || code;
      const q = d.quote || {};
      sideEls.stockMeta.textContent = d.code +
        (q.price != null ? " · " + num(q.price) + " " + sign(q.pct, 2, "%") : "");
      sideStockSeries = d.series || [];
      applySideStockBars();
      updateMergeChart();
    } catch (err) {
      if (token === sideStockToken) {
        sideEls.stockMeta.textContent = "加载失败：" + err.message;
      }
    }
  }

  sideEls.boardBars.addEventListener("change", applySideBars);
  sideEls.stockBars.addEventListener("change", applySideStockBars);
  sideEls.mergeBars.addEventListener("change", updateMergeChart);

  function closeBigView(panel) {
    if (!panel || !panel.classList.contains("big-view")) return;
    panel.classList.remove("big-view");
    document.body.classList.remove("big-view-open");
    window.dispatchEvent(new Event("resize"));
    setTimeout(() => window.dispatchEvent(new Event("resize")), 80);
  }

  function openBigView(panel) {
    document.querySelectorAll(".big-view").forEach((node) => {
      if (node !== panel) closeBigView(node);
    });
    panel.classList.add("big-view");
    document.body.classList.add("big-view-open");
    window.dispatchEvent(new Event("resize"));
    setTimeout(() => window.dispatchEvent(new Event("resize")), 80);
  }

  function toggleBigView(panel) {
    if (!panel) return;
    if (document.fullscreenElement) {
      if (document.exitFullscreen) document.exitFullscreen();
      return;
    }
    if (panel.classList.contains("big-view")) {
      closeBigView(panel);
      return;
    }
    if (!panel.requestFullscreen) {
      openBigView(panel);
      return;
    }
    try {
      const request = panel.requestFullscreen();
      if (request && request.catch) request.catch(() => openBigView(panel));
    } catch (e) {
      openBigView(panel);
    }
  }

  [els.name, mainStockTitle].forEach((node) => {
    if (node) {
      node.addEventListener("dblclick", () => toggleBigView(mainStockPanel));
    }
  });
  if (sideEls.stockName) {
    sideEls.stockName.addEventListener("dblclick", () => toggleBigView(sideEls.stockBlock));
  }
  document.addEventListener("fullscreenchange", () => {
    window.dispatchEvent(new Event("resize"));
    setTimeout(() => window.dispatchEvent(new Event("resize")), 80);
  });

  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") {
      document.querySelectorAll(".big-view").forEach(closeBigView);
      return;
    }
    if (event.key !== "ArrowUp" && event.key !== "ArrowDown") return;
    if (event.ctrlKey || event.altKey || event.metaKey || event.shiftKey) return;
    const target = event.target;
    if (target && (target.tagName === "INPUT" || target.tagName === "TEXTAREA"
      || target.tagName === "SELECT" || target.isContentEditable)) return;

    let context = null;
    if (!sideEls.view.classList.contains("hidden") && sideStockListVisible
        && sideStocks.length) {
      context = {
        list: sideStocks,
        current: sideStockCode,
        select: selectSideStock,
      };
    } else if (!els.result.classList.contains("hidden") && lastSectorStocks.length) {
      context = {
        list: lastSectorStocks,
        current: (els.code.textContent || "").trim(),
        select: runSearch,
      };
    }
    if (!context) return;

    event.preventDefault();
    const step = event.key === "ArrowDown" ? 1 : -1;
    const current = context.list.findIndex((s) => s.code === context.current);
    let next;
    if (current < 0) {
      next = step > 0 ? 0 : context.list.length - 1;
    } else {
      next = (current + step + context.list.length) % context.list.length;
    }
    context.select(context.list[next].code);
  });

  sideEls.tabs.forEach((tab) => {
    tab.addEventListener("click", () => {
      if (tab.dataset.kind === sideKind) return;
      sideKind = tab.dataset.kind;
      sideEls.tabs.forEach((t) => t.classList.toggle("active", t === tab));
      sideBoardName = null;
      sideStockCode = null;
      hideSideStock();
      hideStrongStocks();
      hide(sideEls.view);
      hide(els.result);
      hide(els.sectorResult);
      show(els.hint);
      loadSideBoards();
    });
  });

  loadSideBoards();

  // ---------- 事件 ----------
  if (form) {
    form.addEventListener("submit", (ev) => {
      ev.preventDefault();
      if (isBoardMode()) runSectorSearch();
      else runSearch();
    });
  }
  if (modeSel) modeSel.addEventListener("change", onModeChange);
  els.sectorFilter.addEventListener("input", applySectorFilter);
  els.sectorStocks.addEventListener("click", (ev) => {
    const tr = ev.target.closest("tr[data-code]");
    if (!tr) return;
    modeSel.value = "stock";
    onModeChange();
    codeInput.value = tr.dataset.code;
    form.requestSubmit();
  });
  // 页面打开时若带 ?code= / ?q= 自动查询
  const params = new URLSearchParams(location.search);
  const initialCode = params.get("code");
  const initialQuery = params.get("q");
  if (initialCode) runSearch(initialCode);
  else if (initialQuery) resolveAndRun(initialQuery);
})();
