/* 指数看盘：上证量价 + 板块量价 + 上证×板块对照 */
(function () {
  "use strict";

  const $ = (sel) => document.querySelector(sel);
  const VOL_INDEX = { scale: 1e8, unit: "亿手" };
  const VOL_BOARD = { scale: 1e8, unit: "亿股" };

  const indexChart = createKlineChart(
    $("#chart-index"), $("#chart-index").closest(".chart-wrap"), $("#tip-index"), VOL_INDEX);
  const boardChart = createKlineChart(
    $("#chart-board"), $("#chart-board").closest(".chart-wrap"), $("#tip-board"), VOL_BOARD);
  const dualChart = createDualKlineChart(
    $("#chart-dual"), $("#chart-dual").closest(".chart-wrap"));
  const dualPanel = $("#name-dual").closest("section");

  let kind = "concept";
  let boardName = "";
  let indexSeries = [];
  let boardSeries = [];
  let boardToken = 0;
  let boardsToken = 0;
  let strengthToken = 0;
  let boards = [];
  let strongData = null;
  const strongModal = $("#strong-modal");
  const strongModalTitle = $("#strong-modal-title");
  const strongModalMeta = $("#strong-modal-meta");
  const strongModalGrid = $("#strong-modal-grid");
  const strongModalClose = $("#strong-modal-close");
  const strongStockCache = new Map();
  let strongModalKind = "industry";
  let strongModalRange = { start: null, end: null };
  let strongModalObserver = null;
  let strongQueue = [];
  let strongActive = 0;

  function num(v, digits = 2) {
    if (v === null || v === undefined || Number.isNaN(v)) return "--";
    return Number(v).toFixed(digits);
  }

  function sign(v, digits = 2, suffix = "") {
    if (v === null || v === undefined || Number.isNaN(v)) return "--";
    return (v > 0 ? "+" : "") + Number(v).toFixed(digits) + suffix;
  }

  function el(tag, cls, text) {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function clear(node) { while (node.firstChild) node.removeChild(node.firstChild); }

  function kindLabel() {
    return kind === "industry" ? "行业板块" : "概念板块";
  }

  async function getJSON(url) {
    const resp = await fetch(url);
    try {
      return await resp.json();
    } catch (e) {
      throw new Error("服务返回异常（HTTP " + resp.status + "）");
    }
  }

  function applyIndexBars() {
    const bars = parseInt($("#bars-index").value, 10) || 60;
    indexChart.setData(indexSeries, Object.assign({}, VOL_INDEX, { bars }));
  }

  function applyBoardBars() {
    const bars = parseInt($("#bars-board").value, 10) || 60;
    boardChart.setData(boardSeries, Object.assign({}, VOL_BOARD, { bars }));
  }

  function updateDual() {
    $("#name-dual").textContent = boardName
      ? "上证指数 × " + boardName
      : "上证指数 × 板块";
    if (!indexSeries.length || !boardSeries.length) {
      $("#meta-dual").textContent = boardName
        ? "板块暂无K线 · ↑↓切换"
        : "双击大图 · ↑↓切换板块";
      dualChart.setData(null);
      return;
    }
    $("#meta-dual").textContent = "仅 K 线 · 双击大图 · ↑↓切换";
    dualChart.setData({
      top: indexSeries,
      bottom: boardSeries,
      topLabel: "上证指数",
      bottomLabel: boardName,
      limit: parseInt($("#bars-dual").value, 10) || 60,
    });
  }

  async function loadIndex() {
    const meta = $("#meta-index");
    meta.textContent = "加载中…";
    try {
      const d = await getJSON("/api/index_analysis?bars=250");
      if (!d.ok) throw new Error(d.error || "加载失败");
      indexSeries = d.series || [];
      const q = d.quote || {};
      meta.textContent = q.price != null
        ? num(q.price) + " " + sign(q.pct, 2, "%")
        : "上证指数";
      applyIndexBars();
      updateDual();
    } catch (err) {
      meta.textContent = "加载失败：" + err.message;
    }
  }

  function renderBoards() {
    const body = $("#sidebar-body");
    clear(body);
    body.append(el("div", "side-title",
      (kind === "industry" ? "行业板块" : "概念板块") + "（" + boards.length + "）"));
    if (!boards.length) {
      body.append(el("div", "sidebar-empty", "没有板块数据"));
      return;
    }
    for (const board of boards) {
      const item = el("button", "board-item");
      item.type = "button";
      item.dataset.name = board.name;
      if (board.name === boardName) item.classList.add("active");
      item.append(el("span", "", board.name));
      if (board.count != null) {
        item.append(el("span", "board-count", board.count + "只"));
      }
      item.addEventListener("click", () => selectBoard(board.name));
      body.append(item);
    }
  }

  function markActiveBoard(name) {
    for (const item of document.querySelectorAll("#sidebar-body .board-item")) {
      item.classList.toggle("active", item.dataset.name === name);
    }
    const active = document.querySelector("#sidebar-body .board-item.active");
    if (active && active.scrollIntoView) {
      active.scrollIntoView({ block: "nearest" });
    }
  }

  function renderStrongSectors(d) {
    const body = $("#strong-sectors");
    const meta = $("#strong-sector-meta");
    clear(body);
    const strong = d.strong || [];
    const isRange = d.mode === "range";
    if (isRange) {
      const a = d.actual_start || d.start;
      const b = d.actual_end || d.end;
      meta.textContent = "区间 " + a + " → " + b + " · "
        + strong.length + " 个";
    } else {
      meta.textContent = "20日超额 > 0 · " + strong.length + " 个"
        + (d.asof ? " · 信号日 " + d.asof : "");
    }
    if (!strong.length) {
      body.append(el("div", "strength-empty", "当前没有强于大盘的" + kindLabel()));
      return;
    }
    for (const s of strong) {
      const row = el("button", "strength-row");
      row.type = "button";
      const main = el("span", "strength-main");
      main.append(el("span", "strength-name", s.name));
      if (s.count != null) main.append(el("span", "strength-sub", s.count + "只"));
      row.append(main);
      if (isRange) {
        row.append(el("span", "strength-metric " + (s.excess >= 0 ? "up" : "down"),
          "区间 " + sign(s.excess * 100, 1, "%")));
      } else {
        row.append(el("span", "strength-metric " + (s.excess20 >= 0 ? "up" : "down"),
          "20日 " + sign(s.excess20 * 100, 1, "%")));
        row.append(el("span", "strength-metric " + ((s.excess60 || 0) >= 0 ? "up" : "down"),
          s.excess60 == null ? "60日 --" : "60日 " + sign(s.excess60 * 100, 1, "%")));
      }
      row.append(el("span", "strength-metric " + ((s.pct || 0) >= 0 ? "up" : "down"),
        "今日 " + sign(s.pct, 2, "%")));
      row.addEventListener("click", () => openStrongSector(s.name));
      body.append(row);
    }
  }

  function pumpStrongQueue() {
    while (strongActive < 3 && strongQueue.length) {
      const task = strongQueue.shift();
      strongActive += 1;
      Promise.resolve().then(task).catch(() => {}).finally(() => {
        strongActive -= 1;
        pumpStrongQueue();
      });
    }
  }

  function enqueueStrong(task) {
    strongQueue.push(task);
    pumpStrongQueue();
  }

  function renderStrongCardStocks(body, data) {
    clear(body);
    const strong = data.strong || [];
    const isRange = data.mode === "range";
    if (!strong.length) {
      body.append(el("div", "card-empty", "暂无跑赢板块的个股"));
      return;
    }
    for (const s of strong) {
      const row = el("button", "strong-stock-row");
      row.type = "button";
      const info = el("span", "strong-stock-info");
      info.append(el("span", "strong-stock-name", s.name || s.code));
      info.append(el("span", "strong-stock-code", s.code));
      row.append(info);
      row.append(el("span", "strong-stock-excess up",
        (isRange ? "区间 " : "20日 ")
        + sign((isRange ? s.excess : s.excess20 || 0) * 100, 1, "%")));
      row.addEventListener("click", () => {
        location.href = "/stock?code=" + encodeURIComponent(s.code);
      });
      body.append(row);
    }
    if (data.note) body.append(el("div", "card-note", data.note));
  }

  async function loadStrongCard(card, sector) {
    const body = card.querySelector(".strong-card-body");
    if (!body) return;
    const key = strongModalKind + ":" + sector.name + ":"
      + (strongModalRange.start || "") + ":" + (strongModalRange.end || "");
    if (strongStockCache.has(key)) {
      renderStrongCardStocks(body, strongStockCache.get(key));
      return;
    }
    try {
      const qs = new URLSearchParams({
        kind: strongModalKind,
        name: sector.name,
        limit: "30",
      });
      if (strongModalRange.start) qs.set("start", strongModalRange.start);
      if (strongModalRange.end) qs.set("end", strongModalRange.end);
      const d = await getJSON("/api/sector_relative_stocks?" + qs.toString());
      if (!d.ok) throw new Error(d.error || "加载失败");
      strongStockCache.set(key, d);
      renderStrongCardStocks(body, d);
    } catch (err) {
      clear(body);
      body.append(el("div", "card-empty", "加载失败：" + err.message));
    }
  }

  function openStrongModal() {
    if (!strongData) return;
    strongModalKind = strongData.kind || kind;
    strongModalRange = {
      start: strongData.start || null,
      end: strongData.end || null,
    };
    const strong = strongData.strong || [];
    strongModalTitle.textContent = "强于大盘的"
      + (strongModalKind === "industry" ? "行业板块" : "概念板块");
    if (strongData.mode === "range") {
      strongModalMeta.textContent = "区间 "
        + (strongData.actual_start || strongData.start || "")
        + " → " + (strongData.actual_end || strongData.end || "")
        + " · " + strong.length + " 个";
    } else {
      strongModalMeta.textContent = strong.length + " 个 · 信号日 "
        + (strongData.asof || "");
    }
    clear(strongModalGrid);
    strongQueue = [];
    strongActive = 0;
    if (strongModalObserver) {
      strongModalObserver.disconnect();
      strongModalObserver = null;
    }
    strongModal.classList.remove("hidden");
    document.body.classList.add("modal-open");

    if (!strong.length) {
      strongModalGrid.append(el("div", "card-empty", "当前没有强于大盘的板块"));
      return;
    }

    const cards = [];
    for (const sector of strong) {
      const card = el("article", "strong-card");
      card.dataset.sector = sector.name;
      const head = el("div", "strong-card-head");
      head.append(el("span", "strong-card-name", sector.name));
      if (sector.count != null) {
        head.append(el("span", "strong-card-count", sector.count + "只"));
      }
      card.append(head);
      const metrics = el("div", "strong-card-metrics");
      if (strongData.mode === "range") {
        metrics.append(el("span", (sector.excess || 0) >= 0 ? "up" : "down",
          "区间 " + sign((sector.excess || 0) * 100, 1, "%")));
      } else {
        metrics.append(el("span", "up",
          "20日 " + sign((sector.excess20 || 0) * 100, 1, "%")));
        if (sector.excess60 != null) {
          metrics.append(el("span", sector.excess60 >= 0 ? "up" : "down",
            "60日 " + sign(sector.excess60 * 100, 1, "%")));
        }
      }
      metrics.append(el("span", (sector.pct || 0) >= 0 ? "up" : "down",
        "今日 " + sign(sector.pct, 2, "%")));
      card.append(metrics);
      const body = el("div", "strong-card-body");
      body.append(el("div", "card-note", "滚动加载…"));
      card.append(body);
      strongModalGrid.append(card);
      cards.push([card, sector]);
    }

    const startLoad = (card, sector) => enqueueStrong(
      () => loadStrongCard(card, sector));

    if (window.IntersectionObserver) {
      strongModalObserver = new IntersectionObserver((entries) => {
        for (const entry of entries) {
          if (!entry.isIntersecting) continue;
          const card = entry.target;
          if (strongModalObserver) strongModalObserver.unobserve(card);
          const sector = strong.find((s) => s.name === card.dataset.sector);
          if (sector) startLoad(card, sector);
        }
      }, { root: strongModalGrid, rootMargin: "200px" });
      for (const [card] of cards) strongModalObserver.observe(card);
    } else {
      for (const [card, sector] of cards) startLoad(card, sector);
    }
  }

  function closeStrongModal() {
    strongModal.classList.add("hidden");
    document.body.classList.remove("modal-open");
    if (strongModalObserver) {
      strongModalObserver.disconnect();
      strongModalObserver = null;
    }
  }

  async function loadStrongSectors() {
    const token = ++strengthToken;
    const body = $("#strong-sectors");
    const meta = $("#strong-sector-meta");
    $("#strong-sector-title").textContent = "强于大盘的" + kindLabel();
    meta.textContent = "加载中…";
    clear(body);
    body.append(el("div", "sidebar-loading", "加载中…"));
    try {
      const startVal = ($("#strong-sector-start").value || "").trim();
      const endVal = ($("#strong-sector-end").value || "").trim();
      const qs = new URLSearchParams({ kind });
      if (startVal) qs.set("start", startVal);
      if (endVal) qs.set("end", endVal);
      const d = await getJSON("/api/industry_strength?" + qs.toString());
      if (token !== strengthToken) return;
      if (!d.ok) throw new Error(d.error || "加载失败");
      strongData = d;
      renderStrongSectors(d);
    } catch (err) {
      if (token !== strengthToken) return;
      clear(body);
      body.append(el("div", "strength-empty", "加载失败：" + err.message));
      meta.textContent = "";
    }
  }

  function openStrongSector(name) {
    selectBoard(name);
  }

  function setKind(newKind) {
    kind = newKind;
    document.querySelectorAll(".side-tab").forEach(
      (t) => t.classList.toggle("active", t.dataset.kind === newKind));
    boardName = "";
    boardSeries = [];
    ++boardToken;
    $("#name-board").textContent = "";
    $("#meta-board").textContent = "请在左侧选择板块";
    boardChart.setData([]);
    updateDual();
    return Promise.all([loadBoards(), loadStrongSectors()]);
  }

  async function loadBoards() {
    const token = ++boardsToken;
    const body = $("#sidebar-body");
    clear(body);
    body.append(el("div", "sidebar-loading", "加载中…"));
    try {
      const d = await getJSON("/api/sectors?kind=" + encodeURIComponent(kind));
      if (token !== boardsToken) return;
      if (!d.ok) throw new Error(d.error || "加载失败");
      boards = d.boards || [];
      renderBoards();
    } catch (err) {
      if (token !== boardsToken) return;
      clear(body);
      body.append(el("div", "sidebar-empty", "加载失败：" + err.message));
    }
  }

  async function selectBoard(name) {
    const token = ++boardToken;
    boardName = name;
    markActiveBoard(name);
    $("#name-board").textContent = name;
    $("#meta-board").textContent = "加载中…";
    boardSeries = [];
    boardChart.setData([]);
    updateDual();
    try {
      const d = await getJSON(
        "/api/sector_index?kind=" + encodeURIComponent(kind) +
        "&name=" + encodeURIComponent(name) + "&bars=250");
      if (token !== boardToken) return;
      if (!d.ok) throw new Error(d.error || "加载失败");
      $("#name-board").textContent = d.board || name;
      boardSeries = d.series || [];
      if (!boardSeries.length) {
        $("#meta-board").textContent = d.note || "暂无K线数据";
        updateDual();
        return;
      }
      const label = d.label || "板块指数";
      const last = boardSeries[boardSeries.length - 1];
      const pct = last && last.pct != null ? " · " + sign(last.pct, 2, "%") : "";
      $("#meta-board").textContent = label + pct;
      applyBoardBars();
      updateDual();
    } catch (err) {
      if (token === boardToken) {
        $("#meta-board").textContent = "加载失败：" + err.message;
        updateDual();
      }
    }
  }

  $("#bars-index").addEventListener("change", applyIndexBars);
  $("#bars-board").addEventListener("change", applyBoardBars);
  $("#bars-dual").addEventListener("change", updateDual);

  $("#strong-sector-title").addEventListener("dblclick", openStrongModal);
  strongModalClose.addEventListener("click", closeStrongModal);
  strongModal.addEventListener("click", (event) => {
    if (event.target === strongModal) closeStrongModal();
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && !strongModal.classList.contains("hidden")) {
      closeStrongModal();
    }
  });

  function openDualMax() {
    dualPanel.classList.add("dual-max");
    document.body.classList.add("dual-max-open");
    window.dispatchEvent(new Event("resize"));
    setTimeout(() => window.dispatchEvent(new Event("resize")), 80);
  }

  function closeDualMax() {
    if (!dualPanel.classList.contains("dual-max")) return;
    dualPanel.classList.remove("dual-max");
    document.body.classList.remove("dual-max-open");
    window.dispatchEvent(new Event("resize"));
    setTimeout(() => window.dispatchEvent(new Event("resize")), 80);
  }

  function toggleDualFullscreen() {
    if (document.fullscreenElement) {
      if (document.exitFullscreen) document.exitFullscreen();
      return;
    }
    if (dualPanel.classList.contains("dual-max")) {
      closeDualMax();
      return;
    }
    if (!dualPanel.requestFullscreen) {
      openDualMax();
      return;
    }
    try {
      const request = dualPanel.requestFullscreen();
      if (request && request.catch) request.catch(() => openDualMax());
    } catch (e) {
      openDualMax();
    }
  }

  $("#name-dual").addEventListener("dblclick", toggleDualFullscreen);
  document.addEventListener("fullscreenchange", () => {
    window.dispatchEvent(new Event("resize"));
    setTimeout(() => window.dispatchEvent(new Event("resize")), 80);
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") closeDualMax();
  });

  function isTypingTarget(target) {
    if (!target) return false;
    const tag = target.tagName;
    return tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT"
      || target.isContentEditable;
  }

  document.addEventListener("keydown", (event) => {
    if (event.key !== "ArrowUp" && event.key !== "ArrowDown") return;
    if (event.ctrlKey || event.altKey || event.metaKey || event.shiftKey) return;
    if (isTypingTarget(event.target)) return;
    if (!strongModal.classList.contains("hidden")) return;
    if (!boards.length) return;
    event.preventDefault();
    const step = event.key === "ArrowDown" ? 1 : -1;
    const current = boards.findIndex((b) => b.name === boardName);
    let next;
    if (current < 0) {
      next = step > 0 ? 0 : boards.length - 1;
    } else {
      next = (current + step + boards.length) % boards.length;
    }
    selectBoard(boards[next].name);
  });

  document.querySelectorAll(".side-tab").forEach((tab) => {
    tab.addEventListener("click", () => {
      if (tab.dataset.kind === kind) return;
      setKind(tab.dataset.kind);
    });
  });

  const todayStr = new Date().toISOString().slice(0, 10);
  [$("#strong-sector-start"), $("#strong-sector-end")].forEach((inp) => {
    if (!inp) return;
    inp.max = todayStr;
    inp.addEventListener("change", loadStrongSectors);
  });

  loadStrongSectors();
  loadBoards();
  loadIndex();
})();
