'use strict';
/* 曲线：每个点单独一栏（单位不同，不用两根纵轴），共用时间轴和十字线。 */
const CHART = (() => {
  const css = n => getComputedStyle(document.documentElement).getPropertyValue(n).trim();
  function ticks(lo, hi, n) {
    const raw = (hi - lo) / n, p = 10 ** Math.floor(Math.log10(raw)), s = [1, 2, 2.5, 5, 10].find(m => m * p >= raw) * p, out = [];
    for (let v = Math.ceil(lo / s) * s; v <= hi + s * 1e-6; v += s) out.push(+v.toPrecision(12));
    return out;
  }
  const LEFT = 74; // 左边留给纵轴的数：放得下 2.000.000，再长的压窄，不裁字
  // 时间刻度按日历走（每天零点、每月 1 号），夏令时那天不会错位；[单位, 每格几个]
  const STEPS = [...[10, 20, 30].map(n => ['s', n]), ...[1, 2, 5, 10, 15, 30].map(n => ['m', n]), ...[1, 2, 3, 6, 12].map(n => ['h', n]), ...[1, 2, 4, 7, 14].map(n => ['d', n]), ...[1, 2, 3, 4, 6, 12, 24, 60, 120].map(n => ['M', n])];
  const MS = { s: 1000, m: 60000, h: 3600000, d: 86400000, M: 30.4 * 86400000 };
  function times([u, n], start, end) {
    const out = [], add = t => { if (t >= start && t <= end && t !== out.at(-1)) out.push(t); }, d = new Date(start), Y = d.getFullYear(), Mo = d.getMonth();
    if (u === 's' || u === 'm') for (let t = Math.ceil(start / (n * MS[u])) * n * MS[u]; t <= end; t += n * MS[u]) add(t);
    else if (u === 'M') for (let k = Math.floor((Y * 12 + Mo) / n) * n, t; (t = +new Date(Math.floor(k / 12), k % 12, 1)) <= end; k += n) add(t);
    else for (let k = d.getDate(), t; (t = +new Date(Y, Mo, k)) <= end; k++) { if (u === 'h') for (let x = 0; x < 24; x += n) add(+new Date(Y, Mo, k, x)); else if (Math.round(Date.UTC(Y, Mo, k) / 86400000) % n === 0) add(t); }
    return out;
  }
  let kept = {};
  /** 挑一种刻度：文字不重叠、不出边、至少两个，格子尽量宽到 110px 左右 */
  function timeTicks(g, start, end, X, left, right, locale) {
    const key = [start, end, left, right, locale].join(); if (kept.key === key) return kept.list; // 几条曲线同一个时间轴，移动光标也不用重算
    const span = end - start, want = Math.max(2, Math.floor((right - left) / 110)); let best = null;
    for (const s of STEPS) {
      if (span / (s[1] * MS[s[0]]) > (right - left) / 20) continue;
      let last = -Infinity, ok = true; const list = [];
      for (const t of times(s, start, end)) {
        const d = new Date(t), date = s[0] === 'd' || s[0] === 'M' || (d.getHours() === 0 && d.getMinutes() === 0 && d.getSeconds() === 0);
        const again = !date && new Date(t - MS.h).getHours() === d.getHours(); // 夏令时结束那晚重复的一小时：标上时区，和前一次分开
        const text = date ? d.toLocaleDateString(locale, s[0] === 'M' && span > 364 * MS.d ? { year: 'numeric', month: 'numeric' } : { month: 'numeric', day: 'numeric' }) : d.toLocaleTimeString(locale, { hour: '2-digit', minute: '2-digit', hourCycle: 'h23', ...(s[0] === 's' ? { second: '2-digit' } : {}) }) + (again ? ` UTC+${-d.getTimezoneOffset() / 60}` : '');
        const x = X(t), half = g.measureText(text).width / 2; if (x - half < left || x + half > right) continue;
        if (x - half < last + 8) { ok = false; break; } last = x + half; list.push([x, text]);
      }
      if (!ok) continue;
      if (!best || (best.length > want ? list.length >= 2 : list.length > best.length)) best = list;
      if (list.length >= 2 && list.length <= want) break;
    }
    kept = { key, list: best || [] }; return kept.list;
  }
  /** lane = {canvas, series:{t,avg,min,max}, lo, hi, bool, fmt, step}；view = {start, end, hover} */
  function draw(lane, view, locale) {
    const cv = lane.canvas, w = cv.clientWidth, h = cv.clientHeight, k = devicePixelRatio || 1;
    if (!w) return;
    if (cv.width !== Math.round(w * k) || cv.height !== Math.round(h * k)) { cv.width = Math.round(w * k); cv.height = Math.round(h * k); }
    const g = cv.getContext('2d'), s = lane.series, L = LEFT, B = 20, T = 8, Rr = 10; g.setTransform(k, 0, 0, k, 0, 0); g.clearRect(0, 0, w, h);
    g.font = '12px system-ui,"Microsoft YaHei",sans-serif'; g.textBaseline = 'middle';
    let lo = Infinity, hi = -Infinity;
    s.t.forEach((_, i) => { if (s.avg[i] != null) { lo = Math.min(lo, s.min[i] ?? s.avg[i]); hi = Math.max(hi, s.max[i] ?? s.avg[i]); } });
    const empty = lo === Infinity;
    if (lane.bool) { lo = 0; hi = 1; } else if (empty) { lo = 0; hi = 1; } else {
      for (const x of [lane.lo, lane.hi]) if (x != null && x > lo - (hi - lo) && x < hi + (hi - lo)) { lo = Math.min(lo, x); hi = Math.max(hi, x); } // 限值离得太远就不为它压扁曲线
      if (hi - lo < 1e-9) { const d = Math.abs(hi) * .05 || 1; lo -= d; hi += d; } else { const d = (hi - lo) * .08; lo -= d; hi += d; }
    }
    const X = t => L + (w - L - Rr) * (t - view.start) / (view.end - view.start), Y = v => T + (h - T - B) * (1 - (v - lo) / (hi - lo));
    g.lineWidth = 1; g.fillStyle = css('--ink2'); g.textAlign = 'right';
    for (const v of lane.bool ? [0, 1] : ticks(lo, hi, 4)) { g.strokeStyle = css('--grid'); g.beginPath(); g.moveTo(L, Math.round(Y(v)) + .5); g.lineTo(w - Rr, Math.round(Y(v)) + .5); g.stroke(); if (!empty) g.fillText(lane.bool ? lane.fmt(v) : v.toLocaleString(locale, { maximumFractionDigits: 6 }), L - 6, Y(v), L - 8); }
    g.textAlign = 'center';
    for (const [x, text] of timeTicks(g, view.start, view.end, X, L - 30, w, locale)) g.fillText(text, x, h - 8);
    if (empty) { g.font = '14px system-ui,"Microsoft YaHei",sans-serif'; g.fillText(lane.empty, L + (w - L) / 2, (h - B) / 2); return; }
    // 限值：虚线，标上数
    g.setLineDash([6, 4]); g.lineWidth = 1.5; g.strokeStyle = css('--ink2'); g.textAlign = 'right';
    for (const [v, n] of [[lane.lo, lane.loName], [lane.hi, lane.hiName]]) if (!lane.bool && v != null && v >= lo && v <= hi) { g.beginPath(); g.moveTo(L, Y(v)); g.lineTo(w - Rr, Y(v)); g.stroke(); g.fillText(`${n} ${lane.fmt(v)}`, w - Rr - 4, Y(v) + (Y(v) < 22 ? 9 : -8)); }
    g.setLineDash([]);
    // 最低～最高的浅色带，平均值的线；没有数据的地方断开
    const blue = css('--blue'); let run = [];
    const flush = () => {
      if (!run.length) return;
      if (!lane.bool) { g.globalAlpha = .14; g.fillStyle = blue; g.beginPath(); run.forEach((i, n) => g[n ? 'lineTo' : 'moveTo'](X(s.t[i]), Y(s.max[i] ?? s.avg[i]))); run.slice().reverse().forEach(i => g.lineTo(X(s.t[i]), Y(s.min[i] ?? s.avg[i]))); g.fill(); g.globalAlpha = 1; }
      g.strokeStyle = blue; g.lineWidth = 2; g.lineJoin = g.lineCap = 'round'; g.beginPath();
      run.forEach((i, n) => { const x = X(s.t[i]), y = Y(s.avg[i]); if (!n) g.moveTo(x, y); else if (lane.bool) { g.lineTo(x, Y(s.avg[run[n - 1]])); g.lineTo(x, y); } else g.lineTo(x, y); });
      if (run.length === 1) g.lineTo(X(s.t[run[0]]) + .1, Y(s.avg[run[0]])); g.stroke(); run = [];
    };
    s.t.forEach((_, i) => { if (s.avg[i] == null) flush(); else run.push(i); }); flush();
    if (view.hover != null && s.t.length) {
      const i = near(s.t, view.hover), x = X(s.t[i]); g.strokeStyle = css('--steel'); g.lineWidth = 1; g.beginPath(); g.moveTo(x, T); g.lineTo(x, h - B); g.stroke();
      if (s.avg[i] != null) { g.fillStyle = css('--card'); g.beginPath(); g.arc(x, Y(s.avg[i]), 6, 0, 7); g.fill(); g.fillStyle = blue; g.beginPath(); g.arc(x, Y(s.avg[i]), 4, 0, 7); g.fill(); }
    }
  }
  function near(a, x) { let l = 0, r = a.length - 1; while (l < r) { const m = (l + r) >> 1; if (a[m] < x) l = m + 1; else r = m; } return l && x - a[l - 1] < a[l] - x ? l - 1 : l; }
  const timeAt = (cv, e, view) => { const b = cv.getBoundingClientRect(), f = (e.clientX - b.left - LEFT) / (b.width - LEFT - 10); return view.start + Math.min(1, Math.max(0, f)) * (view.end - view.start); };
  return { draw, near, timeAt };
})();
