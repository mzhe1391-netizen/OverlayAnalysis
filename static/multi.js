/* 三图看盘：上证指数固定 + 两个可选个股/板块，仅 K 线与量价 */
(function () {
  "use strict";

  const $ = (sel) => document.querySelector(sel);
  const VOL_STOCK = { scale: 10000, unit: "万手" };
  const VOL_SECTOR = { scale: 1e8, unit: "亿股" };
  const VOL_INDEX = { scale: 1e8, unit: "亿手" };
  const charts = {};
  const boardNamesByKind = {};
  const panelSeries = {};   // id -> { series, volOpts }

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

  async function getJSON(url) {
    const resp = await fetch(url);
    try {
      return await resp.json();
    } catch (e) {
      throw new Error("服务返回异常（HTTP " + resp.status + "）");
    }
  }

  function initChart(id) {
    charts[id] = createKlineChart(
      $("#chart-" + id),
      $("#panel-" + id).querySelector(".multi-chart"),
      $("#tip-" + id),
      VOL_STOCK
    );
  }

  function renderChart(id, data, volOpts) {
    panelSeries[id] = { series: data.series || [], volOpts };
    applyBars(id);
  }

  function applyBars(id) {
    const select = $("#bars-" + id);
    const bars = select ? parseInt(select.value, 10) || 60 : 60;
    const rec = panelSeries[id];
    if (!rec) {
      charts[id].setData([]);
      return;
    }
    charts[id].setData(rec.series, Object.assign({}, rec.volOpts, { bars }));
  }

  function clearPanelSeries(id) {
    panelSeries[id] = null;
    charts[id].setData([]);
  }

  async function loadIndex() {
    const meta = $("#meta-1");
    meta.textContent = "加载中…";
    try {
      const d = await getJSON("/api/index_analysis?bars=250");
      if (!d.ok) throw new Error(d.error || "加载失败");
      const q = d.quote || {};
      meta.textContent = q.price != null
        ? num(q.price) + "  " + sign(q.pct, 2, "%")
        : "日 K 线";
      renderChart(1, d, VOL_INDEX);
    } catch (err) {
      meta.textContent = "加载失败：" + err.message;
    }
  }

  function makePanel(id) {
    return {
      id,
      type: $("#type-" + id),
      input: $("#q-" + id),
      list: $("#boards-" + id),
      btn: $("#load-" + id),
      name: $("#name-" + id),
      meta: $("#meta-" + id),
      stockRow: $("#stock-row-" + id),
      stockSel: $("#stock-" + id),
      token: 0,
      sectorData: null,
    };
  }

  const panels = [makePanel(2), makePanel(3)];

  async function loadBoardNames(kind, list) {
    try {
      if (!boardNamesByKind[kind]) {
        const d = await getJSON("/api/sectors?kind=" + encodeURIComponent(kind));
        if (!d.ok) return;
        boardNamesByKind[kind] = (d.boards || []).map((b) => b.name);
      }
      clear(list);
      for (const name of boardNamesByKind[kind]) {
        const opt = document.createElement("option");
        opt.value = name;
        list.append(opt);
      }
    } catch (e) { /* 提示列表失败不影响手动输入 */ }
  }

  function applyPlaceholder(p) {
    const type = p.type.value;
    if (type === "stock") {
      p.input.placeholder = "股票名称或代码";
      p.input.removeAttribute("list");
    } else {
      p.input.placeholder = type === "industry"
        ? "行业板块，如 半导体" : "概念板块，如 华为汽车";
      p.input.setAttribute("list", "boards-" + p.id);
      loadBoardNames(type, p.list);
    }
  }

  function onTypeChange(p) {
    applyPlaceholder(p);
    p.input.value = "";
    p.name.textContent = "";
    p.meta.textContent = "";
    p.sectorData = null;
    hideStockPicker(p);
    clearPanelSeries(p.id);
  }

  function hideStockPicker(p) {
    p.sectorData = null;
    if (p.stockRow) p.stockRow.classList.add("hidden");
    if (p.stockSel) {
      p.stockSel.value = "";
      clear(p.stockSel);
    }
  }

  function populateStockPicker(p, stocks) {
    if (!p.stockSel || !p.stockRow) return;
    clear(p.stockSel);
    const indexOpt = document.createElement("option");
    indexOpt.value = "";
    indexOpt.textContent = "板块指数（不选个股）";
    p.stockSel.append(indexOpt);
    for (const s of stocks) {
      const opt = document.createElement("option");
      opt.value = s.code;
      opt.textContent = s.name + "（" + s.code + "）";
      p.stockSel.append(opt);
    }
    p.stockSel.value = "";
    p.stockRow.classList.remove("hidden");
  }

  function showSectorResult(p, d) {
    p.name.textContent = d.board || p.input.value.trim();
    p.meta.textContent = (d.label || "板块指数") +
      " · " + (p.type.value === "industry" ? "行业" : "概念");
    if (!d.series || !d.series.length) {
      p.meta.textContent = d.note || "暂无K线数据";
      clearPanelSeries(p.id);
      return;
    }
    renderChart(p.id, d, VOL_SECTOR);
  }

  async function loadStockInPanel(p, code) {
    const token = ++p.token;
    p.meta.textContent = "加载中…";
    p.name.textContent = "";
    clearPanelSeries(p.id);
    try {
      const d = await getJSON(
        "/api/analyze?code=" + encodeURIComponent(code) + "&window=20&bars=250");
      if (token !== p.token) return;
      if (!d.ok) throw new Error(d.error || "加载失败");
      p.name.textContent = d.name || code;
      const q = d.quote || {};
      p.meta.textContent = "板块个股 · " + d.code +
        (q.price != null ? " · " + num(q.price) + " " + sign(q.pct, 2, "%") : "");
      renderChart(p.id, d, VOL_STOCK);
    } catch (err) {
      if (token === p.token) p.meta.textContent = "加载失败：" + err.message;
    }
  }

  async function loadPanel(p) {
    const query = p.input.value.trim();
    if (!query) return;
    const type = p.type.value;
    const token = ++p.token;

    p.meta.textContent = "加载中…";
    p.name.textContent = "";
    hideStockPicker(p);
    clearPanelSeries(p.id);

    try {
      if (type === "stock") {
        const d = await getJSON(
          "/api/analyze?code=" + encodeURIComponent(query) + "&window=20&bars=250");
        if (token !== p.token) return;
        if (!d.ok) throw new Error(d.error || "加载失败");
        p.name.textContent = d.name || d.code;
        const q = d.quote || {};
        p.meta.textContent = "个股 · " + d.code +
          (q.price != null ? " · " + num(q.price) + " " + sign(q.pct, 2, "%") : "");
        renderChart(p.id, d, VOL_STOCK);
      } else {
        const [dRes, sRes] = await Promise.allSettled([
          getJSON("/api/sector_index?kind=" + encodeURIComponent(type) +
            "&name=" + encodeURIComponent(query) + "&bars=250"),
          p.id === 3
            ? getJSON("/api/sector?kind=" + encodeURIComponent(type) +
              "&name=" + encodeURIComponent(query))
            : Promise.resolve(null),
        ]);
        if (token !== p.token) return;
        if (dRes.status !== "fulfilled") throw new Error("板块数据加载失败");
        const d = dRes.value;
        if (!d.ok) throw new Error(d.error || "加载失败");
        p.sectorData = d;
        showSectorResult(p, d);
        if (p.id === 3 && sRes.status === "fulfilled" &&
            sRes.value && sRes.value.ok) {
          populateStockPicker(p, sRes.value.stocks || []);
        }
      }
    } catch (err) {
      if (token === p.token) p.meta.textContent = "加载失败：" + err.message;
    }
  }

  function bindStockPicker(p) {
    if (!p.stockSel) return;
    p.stockSel.addEventListener("change", async () => {
      const code = p.stockSel.value;
      if (!code) {
        if (p.sectorData) showSectorResult(p, p.sectorData);
        return;
      }
      await loadStockInPanel(p, code);
    });
  }

  // ---------- 初始化 ----------
  initChart(1);
  initChart(2);
  initChart(3);

  panels.forEach((p) => {
    applyPlaceholder(p);
    p.type.addEventListener("change", () => onTypeChange(p));
    p.btn.addEventListener("click", () => loadPanel(p));
    p.input.addEventListener("keydown", (ev) => {
      if (ev.key === "Enter") {
        ev.preventDefault();
        loadPanel(p);
      }
    });
    bindStockPicker(p);
  });

  [1, 2, 3].forEach((id) => {
    const select = $("#bars-" + id);
    if (select) select.addEventListener("change", () => applyBars(id));
  });

  loadIndex();
  loadPanel(panels[0]);   // 图2：默认 600519 个股
  loadPanel(panels[1]);   // 图3：默认 半导体 行业板块
})();
