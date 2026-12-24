// Trusted offline renderer only. The validated SVG travels as data, never as HTML.
"use strict";
async function measure(encoded) {
  const width = 1800, height = 1200;
  const source = new TextDecoder().decode(Uint8Array.from(atob(encoded), c => c.charCodeAt(0)));
  const parsed = new DOMParser().parseFromString(source, "image/svg+xml");
  if (parsed.documentElement.localName !== "svg") throw new Error("SVG parse failure");
  const host = document.getElementById("sheet").attachShadow({mode: "closed"});
  const svg = document.importNode(parsed.documentElement, true);
  host.append(svg);
  if (!shown(svg)) return {labels: [], pads: []};
  if (!svg.hasAttribute("viewBox")) {
    const rect = svg.getBoundingClientRect();
    svg.setAttribute("viewBox", [0, 0, rect.width, rect.height].join(" "));
  }
  svg.setAttribute("width", width);
  svg.setAttribute("height", height);
  svg.style.setProperty("width", width + "px", "important");
  svg.style.setProperty("height", height + "px", "important");
  svg.style.setProperty("display", "block", "important");

  function shown(node) {
    if (node.closest("defs,mask,clipPath,pattern,marker,symbol,filter")) return false;
    if (getComputedStyle(node).visibility !== "visible") return false;
    for (let p = node; p; p = p.parentElement) {
      const css = getComputedStyle(p);
      if (css.display === "none" || Number(css.opacity) === 0) return false;
    }
    return true;
  }
  const round = n => Math.round(n * 100) / 100;
  const bounds = node => {
    const r = node.getBoundingClientRect();
    return [r.x, r.y, r.width, r.height].map(round);
  };
  const labels = [], candidates = [];
  for (const node of svg.querySelectorAll("text")) {
    if (!shown(node)) continue;
    const text = document.createTreeWalker(node, NodeFilter.SHOW_TEXT);
    let value = "";
    while (text.nextNode()) {
      const owner = text.currentNode.parentElement;
      if (!owner.closest("title,desc,style") && shown(owner)) value += text.currentNode.data;
    }
    value = value.trim().replace(/\s+/g, " ");
    const rect = bounds(node);
    const matrix = node.getScreenCTM();
    if (!value || !matrix || !rect[2] || !rect[3]) continue;
    const font = parseFloat(getComputedStyle(node).fontSize) * Math.hypot(matrix.c, matrix.d);
    labels.push([value.slice(0, 512), ...rect, round(font)]);
  }
  for (const node of svg.querySelectorAll("rect,use")) {
    if (!shown(node)) continue;
    const [x,y,w,h] = bounds(node);
    const short = Math.min(w,h), long = Math.max(w,h);
    if (short < 2 || long < short * 1.15 || long > 8 * short || long > 160) continue;
    if (x < 0 || y < 0 || x + w > width || y + h > height) continue;
    candidates.push({node, rect: [x,y,w,h]});
  }
  if (labels.length > 512 || candidates.length > 2048) throw new Error("Measurement limit exceeded");

  // Compare identical rasters with and without text. Background artwork alone
  // never qualifies as text contrast, even on a detailed copper pour.
  async function pixels() {
    const img = new Image();
    const xml = new XMLSerializer().serializeToString(svg);
    img.src = "data:image/svg+xml;charset=utf-8," + encodeURIComponent(xml);
    await img.decode();
    const canvas = document.createElement("canvas");
    canvas.width = width;
    canvas.height = height;
    const ctx = canvas.getContext("2d", {willReadFrequently: true});
    ctx.fillStyle = "white";
    ctx.fillRect(0, 0, width, height);
    ctx.drawImage(img, 0, 0, width, height);
    return ctx.getImageData(0, 0, width, height).data;
  }
  const withText = await pixels();
  for (const node of svg.querySelectorAll("text")) node.style.setProperty("opacity","0","important");
  const withoutText = await pixels();
  for (const {node} of candidates) node.style.setProperty("opacity","0","important");
  const withoutPads = await pixels();
  const linear = Array.from({length: 256}, (_, n) =>
    n <= 10 ? n / 3294.6 : ((n / 255 + 0.055) / 1.055) ** 2.4);
  const luminance = (p, i) => 0.05 + 0.2126 * linear[p[i]] +
    0.7152 * linear[p[i + 1]] + 0.0722 * linear[p[i + 2]];
  let budget = 32 * width * height;
  for (const row of labels) {
    const [,x,y,w,h] = row;
    let ink = 0, contrast = 0;
    for (let j = Math.max(Math.floor(y), 0); j < Math.min(y+h, height); j++) {
      for (let k = Math.max(Math.floor(x), 0); k < Math.min(x+w, width); k++) {
        if (--budget < 0) throw new Error("Measurement limit exceeded");
        const i = (j * width + k) * 4;
        const a = luminance(withText, i), b = luminance(withoutText, i);
        const ratio = Math.max(a, b) / Math.min(a, b);
        if (ratio >= 1.1) ink++;
        if (ratio >= 3) contrast++;
      }
    }
    row.push(ink, contrast);
  }
  const pads = [];
  for (const {rect} of candidates) {
    const [x,y,w,h] = rect;
    let visible = 0;
    for (let j = Math.floor(y); j < y+h; j++) {
      for (let k = Math.floor(x); k < x+w; k++) {
        const i = (j * width + k) * 4;
        const a = luminance(withoutText, i), b = luminance(withoutPads, i);
        if (Math.max(a,b) >= 1.1 * Math.min(a,b)) visible++;
      }
    }
    if (visible >= w*h*0.1) pads.push(rect);
  }
  // A compound path can paint many pads. Look for uninterrupted rectangular
  // runs of the same colour in the text-free image as well as native boxes.
  const rgb = new Uint32Array(withoutText.buffer);
  for (const transpose of [false, true]) {
    const cols = transpose ? height : width, rows = transpose ? width : height;
    const at = (col, row) => rgb[transpose ? col * width + row : row * width + col];
    let last = new Map();
    for (let y = 0; y <= rows; y++) {
      const current = new Map();
      for (let x = 0; x < cols && y < rows;) {
        const color = at(x,y), first = x;
        while (++x < cols && color === at(x,y)) {}
        const w = x - first;
        if (w < 7 || w > 160) continue;
        const key = first * cols + w, old = last.get(key);
        if (old && old.color === color) {
          current.set(key, old);
          last.delete(key);
        } else {
          current.set(key, {first, y, w, color});
        }
      }
      for (const block of last.values()) {
        const h = y - block.y, w = block.w;
        if (h < 4 || w < h * 1.15 || w > h * 8) continue;
        pads.push(transpose ? [block.y,block.first,h,w] : [block.first,block.y,w,h]);
        if (pads.length > 2048) throw new Error("Measurement limit exceeded");
      }
      last = current;
    }
  }
  return {labels, pads};
}
