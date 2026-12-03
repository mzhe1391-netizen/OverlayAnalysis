/* 共用 K 线图表组件：window.createKlineChart(canvas, wrap, tooltip, volOpts) */
(function () {
  "use strict";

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

  function escapeHtml(s) {
    return String(s).replace(/[&<>"']/g, (c) => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
    }[c]));
  }

  const DRAW_TOOLS = [
    { id: "segment", label: "线段", title: "点击两个点画线段" },
    { id: "line", label: "直线", title: "点击两个点画无限延长直线" },
    { id: "hsegment", label: "水平线段", title: "点击两个点画水平线段（以第一点价格为准）" },
    { id: "hline", label: "水平直线", title: "点击一个点画贯穿图表的水平线" },
  ];

  const DRAW_COLORS = [
    { name: "黄色", value: "#e8c147" },
    { name: "红色", value: "#f0505a" },
    { name: "蓝色", value: "#4a9eff" },
    { name: "绿色", value: "#2fbf71" },
  ];

  const TIMELINE_H = 30;

  function createKlineChart(canvas, wrap, tooltip, volOpts) {
    let chartData = null;
    let fullData = null;
    let visibleBars = 60;
    let windowStart = 0;
    let hoverIndex = -1;
    let volCfg = volOpts || { scale: 10000, unit: "万手" };
    let timeline = null;
    let timelineStart = null;
    let timelineEnd = null;
    let timelineSlider = null;
    let panDrag = null;

    // 画线状态（每个图表实例独立）
    let geometry = null;
    let drawings = [];
    let activeTool = null;
    let activeColor = DRAW_COLORS[0].value;
    let pendingPoint = null;
    let pendingPx = null;
    let hoverPx = null;
    let eraseMode = false;
    let eraseHover = -1;
    let lastBarKey = null;
    let toolbar = null;

    function drawChart() {
      if (toolbar) toolbar.classList.toggle("hidden", !chartData || chartData.length < 2);
      if (!canvas || !wrap || !chartData || chartData.length < 2) return;

      const toolbarH = (toolbar && !toolbar.classList.contains("hidden"))
        ? toolbar.offsetHeight + 6 : 0;

      const dpr = window.devicePixelRatio || 1;
      const W = wrap.clientWidth;
      const H = wrap.clientHeight;
      canvas.width = Math.round(W * dpr);
      canvas.height = Math.round(H * dpr);

      const ctx = canvas.getContext("2d");
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, W, H);

      const padL = 54, padR = 14, padT = 16 + toolbarH;
      const padB = 22 + TIMELINE_H, gap = 16;
      const priceBottom = (H - padB) * 0.66;
      const volTop = priceBottom + gap;
      const volBottom = H - padB;
      const innerW = W - padL - padR;
      const n = chartData.length;
      const step = innerW / n;
      const x = (i) => padL + step * (i + 0.5);

      const highs = chartData.map((d) => d.high).filter((v) => v != null);
      const lows = chartData.map((d) => d.low).filter((v) => v != null);
      let min = Math.min(...lows), max = Math.max(...highs);
      const range = max - min || 1;
      min -= range * 0.05;
      max += range * 0.05;
      const priceH = priceBottom - padT;
      const yPrice = (v) => padT + (max - v) / (max - min) * priceH;

      const allDates = (fullData || chartData).map((d) => d.date);
      const fullDateToIndex = {};
      allDates.forEach((d, i) => { fullDateToIndex[d] = i; });
      geometry = {
        padL, padR, padT, priceBottom,
        plot: { x0: padL, x1: W - padR, y0: padT, y1: priceBottom },
        n, step,
        xAt: x,
        yPrice,
        yToPrice: (y) => max - (y - padT) / priceH * (max - min),
        indexAtX: (px) => Math.max(0, Math.min(n - 1, Math.floor((px - padL) / step))),
        xForDate: (date) => {
          let idx = fullDateToIndex[date];
          if (idx == null) {
            let i = 0;
            while (i < allDates.length && allDates[i] < date) i++;
            if (i <= 0) idx = 0;
            else if (i >= allDates.length) idx = allDates.length - 1;
            else idx = i;
          }
          return x(idx - windowStart);
        },
      };

      const vols = chartData.map((d) => d.volume || 0);
      const maxVol = Math.max(...vols, 1);
      const volH = volBottom - volTop;
      const yVol = (v) => volBottom - (v / maxVol) * volH;

      const upColor = "#f0505a", downColor = "#2fbf71", grid = "#232c3a", label = "#77869a";

      // 网格与价格刻度
      ctx.font = "11px 'Microsoft YaHei', sans-serif";
      ctx.textAlign = "right";
      ctx.textBaseline = "middle";
      const ticks = 4;
      for (let t = 0; t <= ticks; t++) {
        const val = min + (max - min) * (t / ticks);
        const y = yPrice(val);
        ctx.strokeStyle = grid;
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(padL, y + 0.5);
        ctx.lineTo(W - padR, y + 0.5);
        ctx.stroke();
        ctx.fillStyle = label;
        ctx.fillText(val.toFixed(2), padL - 8, y);
      }

      // 成交量基线
      ctx.strokeStyle = grid;
      ctx.beginPath();
      ctx.moveTo(padL, volBottom + 0.5);
      ctx.lineTo(W - padR, volBottom + 0.5);
      ctx.stroke();
      ctx.textAlign = "left";
      ctx.fillStyle = label;
      ctx.fillText("成交量 " + (maxVol / volCfg.scale).toFixed(0) + " " + volCfg.unit,
        padL, volTop + 6);

      // 成交量柱：颜色与 K 线一致（收 >= 开为红，否则绿）
      const barW = Math.max(1.5, step * 0.62);
      chartData.forEach((d, i) => {
        const v = d.volume || 0;
        const top = yVol(v);
        const upBar = (d.open == null || d.close == null)
          ? (d.pct || 0) >= 0
          : d.close >= d.open;
        ctx.fillStyle = upBar ? "rgba(240,80,90,.55)" : "rgba(47,191,113,.55)";
        ctx.fillRect(x(i) - barW / 2, top, barW, volBottom - top);
      });

      // K 线：影线 + 实体
      const candleW = Math.max(1.5, Math.min(step * 0.62, 14));
      chartData.forEach((d, i) => {
        if (d.open == null || d.high == null || d.low == null || d.close == null) return;
        const cx = x(i);
        const up = d.close >= d.open;
        const color = up ? upColor : downColor;

        ctx.strokeStyle = color;
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(cx + 0.5, yPrice(d.high));
        ctx.lineTo(cx + 0.5, yPrice(d.low));
        ctx.stroke();

        const yOpen = yPrice(d.open);
        const yClose = yPrice(d.close);
        const top = Math.min(yOpen, yClose);
        const bodyH = Math.max(1, Math.abs(yClose - yOpen));
        ctx.fillStyle = up ? "rgba(240,80,90,.9)" : "rgba(47,191,113,.9)";
        ctx.fillRect(cx - candleW / 2, top, candleW, bodyH);
      });

      // 用户画线（在 K 线之上、十字线之下）
      drawUserDrawings(ctx);

      // 悬停十字线
      if (hoverIndex >= 0 && hoverIndex < n) {
        const d = chartData[hoverIndex];
        const cx = x(hoverIndex);
        ctx.strokeStyle = "rgba(255,255,255,.28)";
        ctx.setLineDash([3, 3]);
        ctx.beginPath();
        ctx.moveTo(cx, padT);
        ctx.lineTo(cx, volBottom);
        ctx.stroke();
        ctx.setLineDash([]);

        ctx.strokeStyle = "rgba(212,169,78,.85)";
        ctx.lineWidth = 1;
        const hTop = yPrice(d.high), hLow = yPrice(d.low);
        ctx.strokeRect(cx - candleW / 2 - 1, hTop - 1, candleW + 2, hLow - hTop + 2);
      }
    }

    // ---------- 画线 ----------
    function pointFromPx(px, py) {
      if (!geometry || !chartData) return null;
      const g = geometry;
      if (px < g.plot.x0 || px > g.plot.x1 ||
          py < g.plot.y0 || py > g.plot.y1) return null;
      const i = g.indexAtX(px);
      const d = chartData[i];
      return {
        date: d.date,
        price: Math.round(g.yToPrice(py) * 100) / 100,
        x: g.xAt(i),
        y: py,
      };
    }

    function strokeLineThrough(ctx, x1, y1, x2, y2, rect) {
      const dx = x2 - x1, dy = y2 - y1;
      if (Math.abs(dx) < 1e-9 && Math.abs(dy) < 1e-9) return;
      let t0 = -Infinity, t1 = Infinity;
      if (Math.abs(dx) < 1e-9) {
        if (x1 < rect.x0 || x1 > rect.x1) return;
      } else {
        let a = (rect.x0 - x1) / dx, b = (rect.x1 - x1) / dx;
        if (a > b) { const t = a; a = b; b = t; }
        t0 = Math.max(t0, a); t1 = Math.min(t1, b);
      }
      if (Math.abs(dy) < 1e-9) {
        if (y1 < rect.y0 || y1 > rect.y1) return;
      } else {
        let a = (rect.y0 - y1) / dy, b = (rect.y1 - y1) / dy;
        if (a > b) { const t = a; a = b; b = t; }
        t0 = Math.max(t0, a); t1 = Math.min(t1, b);
      }
      if (t0 > t1) return;
      ctx.moveTo(x1 + dx * t0, y1 + dy * t0);
      ctx.lineTo(x1 + dx * t1, y1 + dy * t1);
    }

    function distanceToSegment(px, py, x1, y1, x2, y2) {
      const dx = x2 - x1, dy = y2 - y1;
      const len2 = dx * dx + dy * dy;
      if (len2 < 1e-9) return Math.hypot(px - x1, py - y1);
      let t = ((px - x1) * dx + (py - y1) * dy) / len2;
      t = Math.max(0, Math.min(1, t));
      return Math.hypot(px - (x1 + t * dx), py - (y1 + t * dy));
    }

    function distanceToLine(px, py, x1, y1, x2, y2) {
      const dx = x2 - x1, dy = y2 - y1;
      const len = Math.hypot(dx, dy);
      if (len < 1e-9) return Math.hypot(px - x1, py - y1);
      return Math.abs(dy * (px - x1) - dx * (py - y1)) / len;
    }

    function hitTestDrawings(px, py) {
      if (!geometry) return -1;
      const g = geometry;
      if (px < g.plot.x0 || px > g.plot.x1 ||
          py < g.plot.y0 || py > g.plot.y1) return -1;
      const threshold = 6;
      let best = -1;
      let bestDist = threshold;
      drawings.forEach((shape, i) => {
        let dist = Infinity;
        if (shape.kind === "hline") {
          dist = Math.abs(py - g.yPrice(shape.p1.price));
        } else if (shape.kind === "hsegment") {
          const y = g.yPrice(shape.p1.price);
          const x1 = g.xForDate(shape.p1.date);
          const x2 = g.xForDate(shape.p2.date);
          const lo = Math.min(x1, x2), hi = Math.max(x1, x2);
          if (px >= lo - threshold && px <= hi + threshold) {
            dist = Math.abs(py - y);
          }
        } else {
          const x1 = g.xForDate(shape.p1.date);
          const y1 = g.yPrice(shape.p1.price);
          const x2 = g.xForDate(shape.p2.date);
          const y2 = g.yPrice(shape.p2.price);
          dist = shape.kind === "line"
            ? distanceToLine(px, py, x1, y1, x2, y2)
            : distanceToSegment(px, py, x1, y1, x2, y2);
        }
        if (dist < bestDist) {
          bestDist = dist;
          best = i;
        }
      });
      return best;
    }

    function drawShape(ctx, shape, preview, highlight) {
      const g = geometry;
      if (!g) return;
      const rect = g.plot;
      ctx.save();
      ctx.beginPath();
      ctx.rect(rect.x0, rect.y0, rect.x1 - rect.x0, rect.y1 - rect.y0);
      ctx.clip();
      ctx.strokeStyle = highlight ? "rgba(255,255,255,.92)" : (shape.color || activeColor);
      ctx.lineWidth = highlight ? 3 : (preview ? 1.2 : 1.5);
      if (preview) ctx.setLineDash([4, 4]);
      ctx.beginPath();
      if (shape.kind === "hline") {
        const y = g.yPrice(shape.p1.price);
        ctx.moveTo(rect.x0, y);
        ctx.lineTo(rect.x1, y);
      } else if (shape.kind === "hsegment") {
        const y = g.yPrice(shape.p1.price);
        ctx.moveTo(g.xForDate(shape.p1.date), y);
        ctx.lineTo(g.xForDate(shape.p2.date), y);
      } else {
        const x1 = g.xForDate(shape.p1.date), y1 = g.yPrice(shape.p1.price);
        const x2 = g.xForDate(shape.p2.date), y2 = g.yPrice(shape.p2.price);
        if (shape.kind === "line") {
          strokeLineThrough(ctx, x1, y1, x2, y2, rect);
        } else {
          ctx.moveTo(x1, y1);
          ctx.lineTo(x2, y2);
        }
      }
      ctx.stroke();
      ctx.restore();
    }

    function drawUserDrawings(ctx) {
      if (!geometry) return;
      drawings.forEach((shape, i) => {
        drawShape(ctx, shape, false, eraseMode && i === eraseHover);
      });

      if (pendingPx) {
        ctx.save();
        ctx.fillStyle = activeColor;
        ctx.beginPath();
        ctx.arc(pendingPx.x, pendingPx.y, 3, 0, Math.PI * 2);
        ctx.fill();
        ctx.restore();
      }

      if (!activeTool || !hoverPx) return;
      const hp = pointFromPx(hoverPx.x, hoverPx.y);
      if (!hp) return;

      if (activeTool === "hline" && !pendingPoint) {
        drawShape(ctx, { kind: "hline", color: activeColor, p1: { price: hp.price } }, true);
      } else if (pendingPoint && activeTool !== "hline") {
        drawShape(ctx, {
          kind: activeTool,
          color: activeColor,
          p1: pendingPoint,
          p2: { date: hp.date, price: hp.price },
        }, true);
      }
    }

    function onClick(ev) {
      if (!geometry) return;
      const rect = wrap.getBoundingClientRect();
      const px = ev.clientX - rect.left;
      const py = ev.clientY - rect.top;

      if (eraseMode) {
        const idx = hitTestDrawings(px, py);
        if (idx >= 0) {
          drawings.splice(idx, 1);
          eraseHover = -1;
          drawChart();
        }
        return;
      }

      if (!activeTool) return;
      const point = pointFromPx(px, py);
      if (!point) return;

      if (activeTool === "hline") {
        drawings.push({
          kind: "hline", color: activeColor, p1: { price: point.price },
        });
        drawChart();
        return;
      }
      if (!pendingPoint) {
        pendingPoint = { date: point.date, price: point.price };
        pendingPx = { x: point.x, y: point.y };
        drawChart();
        return;
      }
      drawings.push({
        kind: activeTool,
        color: activeColor,
        p1: pendingPoint,
        p2: { date: point.date, price: point.price },
      });
      pendingPoint = null;
      pendingPx = null;
      drawChart();
    }

    function onContextMenu(ev) {
      if (!activeTool) return;
      ev.preventDefault();
      pendingPoint = null;
      pendingPx = null;
      drawChart();
    }

    function onKeyDown(ev) {
      if (ev.key !== "Escape") return;
      if (eraseMode) {
        setEraseMode(false);
        return;
      }
      if (!activeTool) return;
      if (pendingPoint) {
        pendingPoint = null;
        pendingPx = null;
        drawChart();
      } else {
        setActiveTool(null);
      }
    }

    function setActiveTool(tool) {
      eraseMode = false;
      eraseHover = -1;
      activeTool = tool;
      pendingPoint = null;
      pendingPx = null;
      hoverPx = null;
      updateCursor();
      updateToolbar();
      drawChart();
    }

    function setEraseMode(on) {
      eraseMode = on;
      eraseHover = -1;
      activeTool = null;
      pendingPoint = null;
      pendingPx = null;
      hoverPx = null;
      updateCursor();
      updateToolbar();
      drawChart();
    }

    function updateCursor() {
      if (!canvas) return;
      if (!eraseMode) {
        canvas.style.cursor = "";
        return;
      }
      canvas.style.cursor = eraseHover >= 0 ? "pointer" : "crosshair";
    }

    function setActiveColor(color) {
      activeColor = color;
      updateToolbar();
    }

    function updateToolbar() {
      if (!toolbar) return;
      toolbar.querySelectorAll(".draw-tool").forEach((btn) => {
        btn.classList.toggle("active", btn.dataset.tool === activeTool);
      });
      const eraseBtn = toolbar.querySelector(".draw-erase");
      if (eraseBtn) eraseBtn.classList.toggle("active", eraseMode);
      toolbar.querySelectorAll(".draw-color").forEach((dot) => {
        dot.classList.toggle("active", dot.dataset.color === activeColor);
      });
    }

    function createToolbar() {
      if (!wrap) return;
      toolbar = document.createElement("div");
      toolbar.className = "draw-toolbar";
      toolbar.addEventListener("mousedown", (ev) => ev.stopPropagation());

      for (const tool of DRAW_TOOLS) {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "draw-tool";
        btn.textContent = tool.label;
        btn.title = tool.title;
        btn.dataset.tool = tool.id;
        btn.addEventListener("click", () => {
          setActiveTool(activeTool === tool.id ? null : tool.id);
        });
        toolbar.append(btn);
      }

      const erase = document.createElement("button");
      erase.type = "button";
      erase.className = "draw-tool draw-erase";
      erase.textContent = "删除";
      erase.title = "点击图中的线，单独删除";
      erase.addEventListener("click", () => setEraseMode(!eraseMode));
      toolbar.append(erase);

      const colors = document.createElement("span");
      colors.className = "draw-colors";
      for (const color of DRAW_COLORS) {
        const dot = document.createElement("button");
        dot.type = "button";
        dot.className = "draw-color";
        dot.style.background = color.value;
        dot.title = color.name;
        dot.dataset.color = color.value;
        dot.addEventListener("click", () => setActiveColor(color.value));
        colors.append(dot);
      }
      toolbar.append(colors);

      const clear = document.createElement("button");
      clear.type = "button";
      clear.className = "draw-clear";
      clear.textContent = "清除";
      clear.title = "清除本图所有画线";
      clear.addEventListener("click", () => {
        drawings = [];
        pendingPoint = null;
        pendingPx = null;
        hoverPx = null;
        eraseHover = -1;
        drawChart();
        updateCursor();
      });
      toolbar.append(clear);

      wrap.appendChild(toolbar);
      updateToolbar();
      toolbar.classList.toggle("hidden", !chartData || chartData.length < 2);
    }

    function windowMaxStart() {
      return fullData ? Math.max(0, fullData.length - visibleBars) : 0;
    }

    function updateTimeline() {
      if (!timeline) return;
      const hasData = Boolean(fullData && fullData.length > 1);
      timeline.classList.toggle("hidden", !hasData);
      if (!hasData) return;
      const maxStart = windowMaxStart();
      const startIdx = Math.max(0, Math.min(windowStart, maxStart));
      const endIdx = Math.min(fullData.length - 1, startIdx + visibleBars - 1);
      if (timelineStart) timelineStart.textContent = String(fullData[startIdx].date);
      if (timelineEnd) timelineEnd.textContent = String(fullData[endIdx].date);
      if (timelineSlider) {
        timelineSlider.max = String(maxStart);
        timelineSlider.value = String(startIdx);
        timelineSlider.disabled = maxStart <= 0;
        const pct = maxStart > 0 ? (startIdx / maxStart) * 100 : 100;
        timelineSlider.style.setProperty("--pct", pct.toFixed(1) + "%");
        timelineSlider.title =
          "拖动查看历史K线（" + fullData[0].date + " ~ " +
          fullData[fullData.length - 1].date + "），←/→ 键也可移动";
      }
    }

    function setWindowStart(index) {
      if (!fullData) return;
      const maxStart = windowMaxStart();
      const next = Math.max(0, Math.min(Math.round(index), maxStart));
      if (next !== windowStart) {
        windowStart = next;
        chartData = fullData.slice(windowStart, windowStart + visibleBars);
        hoverIndex = -1;
        pendingPoint = null;
        pendingPx = null;
        hoverPx = null;
        hide(tooltip);
        drawChart();
      }
      updateTimeline();
    }

    function createTimeline() {
      if (!wrap) return;
      timeline = document.createElement("div");
      timeline.className = "chart-timeline hidden";
      timelineStart = document.createElement("span");
      timelineStart.className = "timeline-date";
      timelineSlider = document.createElement("input");
      timelineSlider.type = "range";
      timelineSlider.className = "timeline-range";
      timelineSlider.min = "0";
      timelineSlider.max = "0";
      timelineSlider.value = "0";
      timelineSlider.step = "1";
      timelineSlider.setAttribute("aria-label", "时间轴");
      timelineSlider.addEventListener("input", () => {
        setWindowStart(parseInt(timelineSlider.value, 10) || 0);
      });
      timelineEnd = document.createElement("span");
      timelineEnd.className = "timeline-date";
      timeline.append(timelineStart, timelineSlider, timelineEnd);
      wrap.appendChild(timeline);
    }

    function onCanvasKeyDown(ev) {
      if (!fullData || fullData.length <= visibleBars) return;
      const step = ev.shiftKey ? 10 : 1;
      if (ev.key === "ArrowLeft") setWindowStart(windowStart - step);
      else if (ev.key === "ArrowRight") setWindowStart(windowStart + step);
      else if (ev.key === "Home") setWindowStart(0);
      else if (ev.key === "End") setWindowStart(windowMaxStart());
      else return;
      ev.preventDefault();
    }

    function onMouseDown(ev) {
      if (ev.button !== 0) return;
      canvas.focus();
      if (activeTool || eraseMode || !geometry || !fullData) return;
      if (windowMaxStart() <= 0) return;
      const rect = wrap.getBoundingClientRect();
      if (!pointFromPx(ev.clientX - rect.left, ev.clientY - rect.top)) return;
      panDrag = { x: ev.clientX, start: windowStart, moved: false };
      ev.preventDefault();
    }

    function onWindowMouseMove(ev) {
      if (!panDrag || !geometry) return;
      const dx = ev.clientX - panDrag.x;
      if (!panDrag.moved && Math.abs(dx) < 3) return;
      panDrag.moved = true;
      const delta = Math.round(dx / Math.max(1, geometry.step));
      setWindowStart(panDrag.start - delta);
      hide(tooltip);
      canvas.style.cursor = "grabbing";
    }

    function onWindowMouseUp() {
      if (!panDrag) return;
      panDrag = null;
      updateCursor();
    }

    function onMove(ev) {
      if (!chartData || chartData.length < 2) return;
      if (panDrag) {
        hide(tooltip);
        return;
      }
      const rect = wrap.getBoundingClientRect();
      const mx = ev.clientX - rect.left;
      const my = ev.clientY - rect.top;
      const padL = 54, padR = 14;
      const innerW = rect.width - padL - padR;
      const step = innerW / chartData.length;
      let i = Math.floor((mx - padL) / step);
      i = Math.max(0, Math.min(chartData.length - 1, i));
      hoverIndex = i;

      if (eraseMode) {
        hoverPx = { x: mx, y: my };
        eraseHover = hitTestDrawings(mx, my);
        hide(tooltip);
        drawChart();
        updateCursor();
        return;
      }

      if (activeTool) {
        hoverPx = { x: mx, y: my };
        hide(tooltip);
        drawChart();
        return;
      }

      drawChart();

      const d = chartData[i];
      const cx = padL + step * (i + 0.5);
      const pct = d.pct == null ? "--" : sign(d.pct, 2, "%");
      const vol = (d.volume || 0) / volCfg.scale;
      tooltip.innerHTML =
        "<div>" + escapeHtml(d.date) + "</div>" +
        "<div>开 " + num(d.open) + "　高 " + num(d.high) + "</div>" +
        "<div>低 " + num(d.low) + "　收 <b>" + num(d.close) + "</b></div>" +
        "<div>涨跌 <span style='color:" + ((d.pct || 0) >= 0 ? "#f0505a" : "#2fbf71") + "'>" + pct + "</span></div>" +
        "<div>成交量 " + num(vol, vol >= 100 ? 0 : 2) + " " + volCfg.unit + "</div>";
      tooltip.style.top = Math.max(40, ev.clientY - rect.top - 8) + "px";
      tooltip.style.left = cx + "px";
      const half = tooltip.offsetWidth / 2 + 8;
      tooltip.style.left =
        Math.min(Math.max(cx, half), rect.width - half) + "px";
      show(tooltip);
    }

    function onLeave() {
      hoverIndex = -1;
      hoverPx = null;
      eraseHover = -1;
      hide(tooltip);
      updateCursor();
      drawChart();
    }

    canvas.tabIndex = 0;
    canvas.addEventListener("mousemove", onMove);
    canvas.addEventListener("mouseleave", onLeave);
    canvas.addEventListener("mousedown", onMouseDown);
    canvas.addEventListener("keydown", onCanvasKeyDown);
    canvas.addEventListener("click", onClick);
    canvas.addEventListener("contextmenu", onContextMenu);
    window.addEventListener("keydown", onKeyDown);
    window.addEventListener("mousemove", onWindowMouseMove);
    window.addEventListener("mouseup", onWindowMouseUp);
    window.addEventListener("resize", drawChart);
    if (window.ResizeObserver) {
      new ResizeObserver(() => drawChart()).observe(wrap);
    }
    createToolbar();
    createTimeline();

    return {
      setData(series, opts) {
        let bars = visibleBars;
        if (opts) {
          if (opts.bars != null) {
            const parsed = parseInt(opts.bars, 10);
            if (!Number.isNaN(parsed) && parsed > 0) bars = parsed;
          }
          if (opts.scale != null || opts.unit != null) {
            volCfg = {
              scale: opts.scale != null ? opts.scale : volCfg.scale,
              unit: opts.unit != null ? opts.unit : volCfg.unit,
            };
          }
        }
        const data = series && series.length ? series : null;
        if (!data) {
          fullData = null;
          chartData = null;
          drawings = [];
          activeTool = null;
          eraseMode = false;
          eraseHover = -1;
          panDrag = null;
          lastBarKey = null;
          windowStart = 0;
          updateCursor();
          updateToolbar();
          hoverIndex = -1;
          hoverPx = null;
          pendingPoint = null;
          pendingPx = null;
          hide(tooltip);
          drawChart();
          updateTimeline();
          return;
        }
        const last = data[data.length - 1];
        const key = String(last.date) + "|" + String(last.close);
        const same = Boolean(lastBarKey) && key === lastBarKey;
        const oldEnd = same ? windowStart + visibleBars : null;
        // 换股票/换板块时清空画线并退出画线模式；仅切换K线根数时保留
        if (!same && lastBarKey) {
          drawings = [];
          activeTool = null;
          eraseMode = false;
          eraseHover = -1;
          updateCursor();
          updateToolbar();
        }
        lastBarKey = key;
        fullData = data;
        visibleBars = Math.max(2, Math.min(bars, data.length));
        const maxStart = Math.max(0, data.length - visibleBars);
        if (same && oldEnd != null) {
          windowStart = oldEnd - visibleBars;
        } else {
          windowStart = maxStart;
        }
        windowStart = Math.max(0, Math.min(windowStart, maxStart));
        chartData = data.slice(windowStart, windowStart + visibleBars);
        hoverIndex = -1;
        hoverPx = null;
        pendingPoint = null;
        pendingPx = null;
        panDrag = null;
        hide(tooltip);
        drawChart();
        updateTimeline();
      },
      draw: drawChart,
    };
  }

  function createDualKlineChart(canvas, wrap) {
    let panels = null;   // [{label, rows}]
    let dates = [];
    let hoverIndex = -1;
    let allDates = [];
    let topMap = {};
    let bottomMap = {};
    let topLabel = "";
    let bottomLabel = "";
    let visibleBars = 60;
    let windowStart = 0;
    let dataKey = null;
    let innerStep = 0;
    let timeline = null;
    let timelineStart = null;
    let timelineEnd = null;
    let timelineSlider = null;
    let panDrag = null;

    // 画线状态（叠加/对照图，两个面板各自独立锚定）
    let geometry = null;
    let drawings = [];
    let activeTool = null;
    let activeColor = DRAW_COLORS[0].value;
    let pendingPoint = null;
    let pendingPx = null;
    let hoverPx = null;
    let eraseMode = false;
    let eraseHover = -1;
    let toolbar = null;

    function resetDrawingState() {
      drawings = [];
      activeTool = null;
      eraseMode = false;
      eraseHover = -1;
      pendingPoint = null;
      pendingPx = null;
      hoverPx = null;
      panDrag = null;
      updateCursor();
      updateToolbar();
    }

    function setData(payload) {
      hoverIndex = -1;
      if (!payload || !payload.top || !payload.bottom) {
        panels = null;
        dates = [];
        allDates = [];
        topMap = {};
        bottomMap = {};
        dataKey = null;
        geometry = null;
        resetDrawingState();
        draw();
        updateTimeline();
        return;
      }
      const tMap = {};
      const bMap = {};
      for (const r of payload.top) tMap[r.date] = r;
      for (const r of payload.bottom) bMap[r.date] = r;
      const common = Object.keys(tMap)
        .filter((d) => bMap[d])
        .sort();
      if (common.length < 2) {
        panels = null;
        dates = [];
        allDates = [];
        dataKey = null;
        geometry = null;
        resetDrawingState();
        draw();
        updateTimeline();
        return;
      }
      const limit = Math.max(2, Math.min(payload.limit || 60, common.length));
      const key = String(payload.topLabel || "") + "|" +
        String(payload.bottomLabel || "") + "|" + common[common.length - 1];
      const same = Boolean(dataKey) && key === dataKey;
      const oldEnd = same ? windowStart + visibleBars : null;
      if (!same && dataKey) {
        geometry = null;
        resetDrawingState();
      }
      dataKey = key;
      topLabel = payload.topLabel || "";
      bottomLabel = payload.bottomLabel || "";
      topMap = tMap;
      bottomMap = bMap;
      allDates = common;
      visibleBars = limit;
      const maxStart = Math.max(0, common.length - visibleBars);
      windowStart = (same && oldEnd != null) ? oldEnd - visibleBars : maxStart;
      windowStart = Math.max(0, Math.min(windowStart, maxStart));
      panDrag = null;
      pendingPoint = null;
      pendingPx = null;
      hoverPx = null;
      eraseHover = -1;
      applyWindow();
    }

    function applyWindow() {
      if (!allDates.length) {
        panels = null;
        dates = [];
      } else {
        const maxStart = Math.max(0, allDates.length - visibleBars);
        windowStart = Math.max(0, Math.min(windowStart, maxStart));
        dates = allDates.slice(windowStart, windowStart + visibleBars);
        if (dates.length < 2) {
          panels = null;
        } else {
          panels = [
            { label: topLabel, rows: dates.map((d) => topMap[d]) },
            { label: bottomLabel, rows: dates.map((d) => bottomMap[d]) },
          ];
        }
      }
      draw();
      updateTimeline();
    }

    function updateTimeline() {
      if (!timeline) return;
      const hasData = allDates.length > 1;
      timeline.classList.toggle("hidden", !hasData);
      if (!hasData) return;
      const maxStart = Math.max(0, allDates.length - visibleBars);
      const startIdx = Math.max(0, Math.min(windowStart, maxStart));
      const endIdx = Math.min(allDates.length - 1, startIdx + visibleBars - 1);
      timelineStart.textContent = String(allDates[startIdx]);
      timelineEnd.textContent = String(allDates[endIdx]);
      timelineSlider.max = String(maxStart);
      timelineSlider.value = String(startIdx);
      timelineSlider.disabled = maxStart <= 0;
      const pct = maxStart > 0 ? (startIdx / maxStart) * 100 : 100;
      timelineSlider.style.setProperty("--pct", pct.toFixed(1) + "%");
      timelineSlider.title =
        "拖动查看历史K线（" + allDates[0] + " ~ " +
        allDates[allDates.length - 1] + "），←/→ 键也可移动";
    }

    function createTimeline() {
      if (!wrap) return;
      timeline = document.createElement("div");
      timeline.className = "chart-timeline hidden";
      timelineStart = document.createElement("span");
      timelineStart.className = "timeline-date";
      timelineSlider = document.createElement("input");
      timelineSlider.type = "range";
      timelineSlider.className = "timeline-range";
      timelineSlider.min = "0";
      timelineSlider.max = "0";
      timelineSlider.value = "0";
      timelineSlider.step = "1";
      timelineSlider.setAttribute("aria-label", "时间轴");
      timelineSlider.addEventListener("input", () => {
        setWindowStart(parseInt(timelineSlider.value, 10) || 0);
      });
      timelineEnd = document.createElement("span");
      timelineEnd.className = "timeline-date";
      timeline.append(timelineStart, timelineSlider, timelineEnd);
      wrap.appendChild(timeline);
    }

    function setWindowStart(index) {
      if (!allDates.length) return;
      const maxStart = Math.max(0, allDates.length - visibleBars);
      const next = Math.max(0, Math.min(Math.round(index), maxStart));
      if (next !== windowStart) {
        windowStart = next;
        hoverIndex = -1;
        pendingPoint = null;
        pendingPx = null;
        hoverPx = null;
        eraseHover = -1;
        applyWindow();
        updateCursor();
      } else {
        updateTimeline();
      }
    }

    function onCanvasKeyDown(ev) {
      if (!allDates.length || allDates.length <= visibleBars) return;
      const step = ev.shiftKey ? 10 : 1;
      if (ev.key === "ArrowLeft") setWindowStart(windowStart - step);
      else if (ev.key === "ArrowRight") setWindowStart(windowStart + step);
      else if (ev.key === "Home") setWindowStart(0);
      else if (ev.key === "End") setWindowStart(allDates.length - visibleBars);
      else return;
      ev.preventDefault();
    }

    function onMouseDown(ev) {
      if (ev.button !== 0) return;
      canvas.focus();
      if (activeTool || eraseMode) return;
      if (!panels || allDates.length <= visibleBars) return;
      panDrag = { x: ev.clientX, start: windowStart, moved: false };
      ev.preventDefault();
    }

    function onWindowMouseMove(ev) {
      if (!panDrag) return;
      const dx = ev.clientX - panDrag.x;
      if (!panDrag.moved && Math.abs(dx) < 3) return;
      panDrag.moved = true;
      const delta = Math.round(dx / Math.max(1, innerStep || 1));
      setWindowStart(panDrag.start - delta);
      canvas.style.cursor = "grabbing";
    }

    function onWindowMouseUp() {
      if (!panDrag) return;
      panDrag = null;
      canvas.style.cursor = "";
    }

    function distanceToSegment(px, py, x1, y1, x2, y2) {
      const dx = x2 - x1, dy = y2 - y1;
      const len2 = dx * dx + dy * dy;
      if (len2 < 1e-9) return Math.hypot(px - x1, py - y1);
      let t = ((px - x1) * dx + (py - y1) * dy) / len2;
      t = Math.max(0, Math.min(1, t));
      return Math.hypot(px - (x1 + t * dx), py - (y1 + t * dy));
    }

    function distanceToLine(px, py, x1, y1, x2, y2) {
      const dx = x2 - x1, dy = y2 - y1;
      const len = Math.hypot(dx, dy);
      if (len < 1e-9) return Math.hypot(px - x1, py - y1);
      return Math.abs(dy * (px - x1) - dx * (py - y1)) / len;
    }

    function strokeLineThrough(ctx, x1, y1, x2, y2, rect) {
      const dx = x2 - x1, dy = y2 - y1;
      if (Math.abs(dx) < 1e-9 && Math.abs(dy) < 1e-9) return;
      let t0 = -Infinity, t1 = Infinity;
      if (Math.abs(dx) < 1e-9) {
        if (x1 < rect.x0 || x1 > rect.x1) return;
      } else {
        let a = (rect.x0 - x1) / dx, b = (rect.x1 - x1) / dx;
        if (a > b) { const t = a; a = b; b = t; }
        t0 = Math.max(t0, a); t1 = Math.min(t1, b);
      }
      if (Math.abs(dy) < 1e-9) {
        if (y1 < rect.y0 || y1 > rect.y1) return;
      } else {
        let a = (rect.y0 - y1) / dy, b = (rect.y1 - y1) / dy;
        if (a > b) { const t = a; a = b; b = t; }
        t0 = Math.max(t0, a); t1 = Math.min(t1, b);
      }
      if (t0 > t1) return;
      ctx.moveTo(x1 + dx * t0, y1 + dy * t0);
      ctx.lineTo(x1 + dx * t1, y1 + dy * t1);
    }

    function panelAt(px, py) {
      const g = geometry;
      if (!g) return -1;
      for (let i = 0; i < g.panels.length; i++) {
        const r = g.panels[i].rect;
        if (px >= r.x0 && px <= r.x1 && py >= r.y0 && py <= r.y1) return i;
      }
      return -1;
    }

    function pointFromPx(px, py) {
      const g = geometry;
      const panelIdx = panelAt(px, py);
      if (panelIdx < 0 || !g) return null;
      const panel = g.panels[panelIdx];
      const i = Math.max(0, Math.min(g.n - 1, Math.floor((px - g.padL) / g.step)));
      return {
        panel: panelIdx,
        date: dates[i],
        price: Math.round(panel.scale.yToPrice(py) * 100) / 100,
        x: g.xAt(i),
        y: py,
      };
    }

    function drawShape(ctx, shape, preview, highlight) {
      const g = geometry;
      if (!g) return;
      const panel = g.panels[shape.panel];
      if (!panel) return;
      const rect = panel.rect;
      const yPrice = panel.scale.yPrice;
      ctx.save();
      ctx.beginPath();
      ctx.rect(rect.x0, rect.y0, rect.x1 - rect.x0, rect.y1 - rect.y0);
      ctx.clip();
      ctx.strokeStyle = highlight ? "rgba(255,255,255,.92)" : (shape.color || activeColor);
      ctx.lineWidth = highlight ? 3 : (preview ? 1.2 : 1.5);
      if (preview) ctx.setLineDash([4, 4]);
      ctx.beginPath();
      if (shape.kind === "hline") {
        const y = yPrice(shape.p1.price);
        ctx.moveTo(rect.x0, y);
        ctx.lineTo(rect.x1, y);
      } else if (shape.kind === "hsegment") {
        const y = yPrice(shape.p1.price);
        ctx.moveTo(g.xForDate(shape.p1.date), y);
        ctx.lineTo(g.xForDate(shape.p2.date), y);
      } else {
        const x1 = g.xForDate(shape.p1.date), y1 = yPrice(shape.p1.price);
        const x2 = g.xForDate(shape.p2.date), y2 = yPrice(shape.p2.price);
        if (shape.kind === "line") {
          strokeLineThrough(ctx, x1, y1, x2, y2, rect);
        } else {
          ctx.moveTo(x1, y1);
          ctx.lineTo(x2, y2);
        }
      }
      ctx.stroke();
      ctx.restore();
    }

    function drawUserDrawings(ctx) {
      if (!geometry) return;
      drawings.forEach((shape, i) => {
        drawShape(ctx, shape, false, eraseMode && i === eraseHover);
      });

      if (pendingPx) {
        ctx.save();
        ctx.fillStyle = activeColor;
        ctx.beginPath();
        ctx.arc(pendingPx.x, pendingPx.y, 3, 0, Math.PI * 2);
        ctx.fill();
        ctx.restore();
      }

      if (!activeTool || !hoverPx) return;
      const hp = pointFromPx(hoverPx.x, hoverPx.y);
      if (!hp) return;
      if (pendingPoint) {
        if (hp.panel !== pendingPoint.panel) return;
        drawShape(ctx, {
          kind: activeTool,
          color: activeColor,
          panel: pendingPoint.panel,
          p1: pendingPoint,
          p2: { date: hp.date, price: hp.price },
        }, true);
      } else if (activeTool === "hline") {
        drawShape(ctx, {
          kind: "hline", color: activeColor,
          panel: hp.panel, p1: { price: hp.price },
        }, true);
      }
    }

    function hitTestDrawings(px, py) {
      const g = geometry;
      const panelIdx = panelAt(px, py);
      if (panelIdx < 0 || !g) return -1;
      const panel = g.panels[panelIdx];
      const yPrice = panel.scale.yPrice;
      const threshold = 6;
      let best = -1;
      let bestDist = threshold;
      drawings.forEach((shape, i) => {
        if (shape.panel !== panelIdx) return;
        let dist = Infinity;
        if (shape.kind === "hline") {
          dist = Math.abs(py - yPrice(shape.p1.price));
        } else if (shape.kind === "hsegment") {
          const y = yPrice(shape.p1.price);
          const x1 = g.xForDate(shape.p1.date);
          const x2 = g.xForDate(shape.p2.date);
          const lo = Math.min(x1, x2), hi = Math.max(x1, x2);
          if (px >= lo - threshold && px <= hi + threshold) {
            dist = Math.abs(py - y);
          }
        } else {
          const x1 = g.xForDate(shape.p1.date);
          const y1 = yPrice(shape.p1.price);
          const x2 = g.xForDate(shape.p2.date);
          const y2 = yPrice(shape.p2.price);
          dist = shape.kind === "line"
            ? distanceToLine(px, py, x1, y1, x2, y2)
            : distanceToSegment(px, py, x1, y1, x2, y2);
        }
        if (dist < bestDist) {
          bestDist = dist;
          best = i;
        }
      });
      return best;
    }

    function updateCursor() {
      if (!canvas) return;
      if (!eraseMode) {
        canvas.style.cursor = "";
        return;
      }
      canvas.style.cursor = eraseHover >= 0 ? "pointer" : "crosshair";
    }

    function updateToolbar() {
      if (!toolbar) return;
      toolbar.querySelectorAll(".draw-tool").forEach((btn) => {
        btn.classList.toggle("active", btn.dataset.tool === activeTool);
      });
      const eraseBtn = toolbar.querySelector(".draw-erase");
      if (eraseBtn) eraseBtn.classList.toggle("active", eraseMode);
      toolbar.querySelectorAll(".draw-color").forEach((dot) => {
        dot.classList.toggle("active", dot.dataset.color === activeColor);
      });
    }

    function setActiveTool(tool) {
      eraseMode = false;
      eraseHover = -1;
      activeTool = tool;
      pendingPoint = null;
      pendingPx = null;
      hoverPx = null;
      updateCursor();
      updateToolbar();
      draw();
    }

    function setEraseMode(on) {
      eraseMode = on;
      eraseHover = -1;
      activeTool = null;
      pendingPoint = null;
      pendingPx = null;
      hoverPx = null;
      updateCursor();
      updateToolbar();
      draw();
    }

    function createToolbar() {
      if (!wrap) return;
      toolbar = document.createElement("div");
      toolbar.className = "draw-toolbar";
      toolbar.addEventListener("mousedown", (ev) => ev.stopPropagation());

      for (const tool of DRAW_TOOLS) {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "draw-tool";
        btn.textContent = tool.label;
        btn.title = tool.title;
        btn.dataset.tool = tool.id;
        btn.addEventListener("click", () => {
          setActiveTool(activeTool === tool.id ? null : tool.id);
        });
        toolbar.append(btn);
      }

      const erase = document.createElement("button");
      erase.type = "button";
      erase.className = "draw-tool draw-erase";
      erase.textContent = "删除";
      erase.title = "点击图中的线，单独删除";
      erase.addEventListener("click", () => setEraseMode(!eraseMode));
      toolbar.append(erase);

      const colors = document.createElement("span");
      colors.className = "draw-colors";
      for (const color of DRAW_COLORS) {
        const dot = document.createElement("button");
        dot.type = "button";
        dot.className = "draw-color";
        dot.style.background = color.value;
        dot.title = color.name;
        dot.dataset.color = color.value;
        dot.addEventListener("click", () => {
          activeColor = color.value;
          updateToolbar();
        });
        colors.append(dot);
      }
      toolbar.append(colors);

      const clear = document.createElement("button");
      clear.type = "button";
      clear.className = "draw-clear";
      clear.textContent = "清除";
      clear.title = "清除当前图所有画线";
      clear.addEventListener("click", () => {
        drawings = [];
        pendingPoint = null;
        pendingPx = null;
        hoverPx = null;
        eraseHover = -1;
        draw();
        updateCursor();
      });
      toolbar.append(clear);

      wrap.appendChild(toolbar);
      updateToolbar();
      toolbar.classList.add("hidden");
    }

    function onClick(ev) {
      if (!geometry) return;
      const rect = wrap.getBoundingClientRect();
      const px = ev.clientX - rect.left;
      const py = ev.clientY - rect.top;

      if (eraseMode) {
        const idx = hitTestDrawings(px, py);
        if (idx >= 0) {
          drawings.splice(idx, 1);
          eraseHover = -1;
          draw();
        }
        return;
      }

      if (!activeTool) return;
      const point = pointFromPx(px, py);
      if (!point) return;

      if (activeTool === "hline") {
        drawings.push({
          kind: "hline", color: activeColor,
          panel: point.panel, p1: { price: point.price },
        });
        draw();
        return;
      }
      if (!pendingPoint) {
        pendingPoint = { panel: point.panel, date: point.date, price: point.price };
        pendingPx = { x: point.x, y: point.y };
        draw();
        return;
      }
      if (point.panel !== pendingPoint.panel) return;
      drawings.push({
        kind: activeTool,
        color: activeColor,
        panel: pendingPoint.panel,
        p1: pendingPoint,
        p2: { date: point.date, price: point.price },
      });
      pendingPoint = null;
      pendingPx = null;
      draw();
    }

    function onContextMenu(ev) {
      if (!activeTool) return;
      ev.preventDefault();
      pendingPoint = null;
      pendingPx = null;
      draw();
    }

    function onKeyDown(ev) {
      if (ev.key !== "Escape") return;
      if (eraseMode) {
        setEraseMode(false);
        return;
      }
      if (!activeTool) return;
      if (pendingPoint) {
        pendingPoint = null;
        pendingPx = null;
        draw();
      } else {
        setActiveTool(null);
      }
    }

    function drawPanel(ctx, rows, label, x0, y0, w, h, scale) {
      const min = scale.min, max = scale.max;
      const yPrice = scale.yPrice;

      const grid = "#232c3a", labelColor = "#77869a";
      ctx.font = "11px 'Microsoft YaHei', sans-serif";
      ctx.textAlign = "right";
      ctx.textBaseline = "middle";
      for (let t = 0; t <= 3; t++) {
        const val = min + (max - min) * (t / 3);
        const y = yPrice(val);
        ctx.strokeStyle = grid;
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(x0, y + 0.5);
        ctx.lineTo(x0 + w, y + 0.5);
        ctx.stroke();
        ctx.fillStyle = labelColor;
        ctx.fillText(val.toFixed(2), x0 - 8, y);
      }

      const n = rows.length;
      const step = w / n;
      const candleW = Math.max(1.5, Math.min(step * 0.6, 12));
      for (let i = 0; i < n; i++) {
        const d = rows[i];
        if (d.open == null || d.high == null || d.low == null || d.close == null) continue;
        const cx = x0 + step * (i + 0.5);
        const up = d.close >= d.open;
        const color = up ? "#f0505a" : "#2fbf71";
        ctx.strokeStyle = color;
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(cx + 0.5, yPrice(d.high));
        ctx.lineTo(cx + 0.5, yPrice(d.low));
        ctx.stroke();
        const top = Math.min(yPrice(d.open), yPrice(d.close));
        const bodyH = Math.max(1, Math.abs(yPrice(d.close) - yPrice(d.open)));
        ctx.fillStyle = up ? "rgba(240,80,90,.9)" : "rgba(47,191,113,.9)";
        ctx.fillRect(cx - candleW / 2, top, candleW, bodyH);
      }

      ctx.textAlign = "left";
      ctx.textBaseline = "alphabetic";
      ctx.fillStyle = "#cfd8e3";
      ctx.font = "12px 'Microsoft YaHei', sans-serif";
      ctx.fillText(label, x0, y0 - 6);
    }

    function panelScale(rows, y0, h) {
      const highs = rows.map((r) => r.high).filter((v) => v != null);
      const lows = rows.map((r) => r.low).filter((v) => v != null);
      let min = Math.min(...lows), max = Math.max(...highs);
      const range = max - min || 1;
      min -= range * 0.06;
      max += range * 0.06;
      return {
        min, max,
        yPrice: (v) => y0 + (max - v) / (max - min) * h,
        yToPrice: (y) => max - (y - y0) / h * (max - min),
      };
    }

    function draw() {
      if (toolbar) toolbar.classList.toggle("hidden", !panels);
      if (!canvas || !wrap) return;
      const dpr = window.devicePixelRatio || 1;
      const W = wrap.clientWidth;
      const H = wrap.clientHeight;
      canvas.width = Math.round(W * dpr);
      canvas.height = Math.round(H * dpr);
      const ctx = canvas.getContext("2d");
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, W, H);
      if (!panels) {
        geometry = null;
        return;
      }

      const toolbarH = (toolbar && !toolbar.classList.contains("hidden"))
        ? toolbar.offsetHeight + 6 : 0;
      const padL = 50, padR = 14, padTop = 22 + toolbarH, gap = 18;
      const padBottom = 22 + TIMELINE_H;
      const panelH = (H - padTop - padBottom - gap) / 2;
      const innerW = W - padL - padR;
      innerStep = innerW / Math.max(1, dates.length);
      const bottomY = padTop + panelH + gap;
      const topScale = panelScale(panels[0].rows, padTop, panelH);
      const bottomScale = panelScale(panels[1].rows, bottomY, panelH);
      drawPanel(ctx, panels[0].rows, panels[0].label, padL, padTop, innerW, panelH, topScale);
      drawPanel(ctx, panels[1].rows, panels[1].label, padL, bottomY, innerW, panelH, bottomScale);

      const fullDateToIndex = {};
      allDates.forEach((d, i) => { fullDateToIndex[d] = i; });
      geometry = {
        padL,
        n: dates.length,
        step: innerStep,
        panels: [
          { rect: { x0: padL, x1: W - padR, y0: padTop, y1: padTop + panelH }, scale: topScale },
          { rect: { x0: padL, x1: W - padR, y0: bottomY, y1: bottomY + panelH }, scale: bottomScale },
        ],
        xAt: (i) => padL + innerStep * (i + 0.5),
        xForDate: (date) => {
          let idx = fullDateToIndex[date];
          if (idx == null) {
            let i = 0;
            while (i < allDates.length && allDates[i] < date) i++;
            if (i <= 0) idx = 0;
            else if (i >= allDates.length) idx = allDates.length - 1;
            else idx = i;
          }
          return padL + innerStep * (idx - windowStart + 0.5);
        },
      };

      drawUserDrawings(ctx);

      if (hoverIndex >= 0 && hoverIndex < dates.length) {
        const cx = padL + innerStep * (hoverIndex + 0.5);
        ctx.strokeStyle = "rgba(255,255,255,.35)";
        ctx.setLineDash([4, 4]);
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(cx, padTop);
        ctx.lineTo(cx, H - padBottom);
        ctx.stroke();
        ctx.setLineDash([]);
      }
    }

    function onMove(ev) {
      if (!panels || panDrag) return;
      const rect = wrap.getBoundingClientRect();
      const mx = ev.clientX - rect.left;
      const my = ev.clientY - rect.top;
      const padL = 50, padR = 14;
      const innerW = rect.width - padL - padR;
      const step = innerW / dates.length;
      let i = Math.floor((mx - padL) / step);
      i = Math.max(0, Math.min(dates.length - 1, i));
      hoverIndex = i;

      if (eraseMode) {
        hoverPx = { x: mx, y: my };
        eraseHover = hitTestDrawings(mx, my);
        draw();
        updateCursor();
        return;
      }
      if (activeTool) {
        hoverPx = { x: mx, y: my };
        draw();
        return;
      }
      draw();
    }

    function onLeave() {
      hoverIndex = -1;
      hoverPx = null;
      eraseHover = -1;
      updateCursor();
      draw();
    }

    canvas.tabIndex = 0;
    canvas.addEventListener("mousemove", onMove);
    canvas.addEventListener("mouseleave", onLeave);
    canvas.addEventListener("mousedown", onMouseDown);
    canvas.addEventListener("keydown", onCanvasKeyDown);
    canvas.addEventListener("click", onClick);
    canvas.addEventListener("contextmenu", onContextMenu);
    window.addEventListener("keydown", onKeyDown);
    window.addEventListener("mousemove", onWindowMouseMove);
    window.addEventListener("mouseup", onWindowMouseUp);
    window.addEventListener("resize", draw);
    if (window.ResizeObserver) {
      new ResizeObserver(() => draw()).observe(wrap);
    }
    createToolbar();
    createTimeline();

    return { setData };
  }

  window.createKlineChart = createKlineChart;
  window.createDualKlineChart = createDualKlineChart;
})();
