// Additional evidence for three-attempt rounds. All distances are display pixels.
// Re-render without selected shapes to exclude concealed marks and strokes.
async function geometry(encoded, labels) {
  const width = 1800, height = 1200;
  const xml = new TextDecoder().decode(Uint8Array.from(atob(encoded), c => c.charCodeAt(0)));
  const parsed = new DOMParser().parseFromString(xml, "image/svg+xml");
  const host = document.createElement("div");
  document.body.append(host);
  const svg = document.importNode(parsed.documentElement, true);
  host.attachShadow({mode: "closed"}).append(svg);
  if (!svg.hasAttribute("viewBox")) {
    const box = svg.getBoundingClientRect();
    svg.setAttribute("viewBox", [0, 0, box.width, box.height].join(" "));
  }
  for (const [name, size] of [["width", width], ["height", height]]) {
    svg.setAttribute(name, size);
    svg.style.setProperty(name, size + "px", "important");
  }
  svg.style.setProperty("display", "block", "important");
  const origin = svg.getBoundingClientRect();
  const off = node => node.style.setProperty("opacity", "0", "important");
  const canvas = document.createElement("canvas");
  canvas.width = width;
  canvas.height = height;
  const ctx = canvas.getContext("2d", {willReadFrequently: true});
  async function raster(source = svg) {
    const img = new Image();
    img.src = "data:image/svg+xml;charset=utf-8," + encodeURIComponent(new XMLSerializer().serializeToString(source));
    await img.decode();
    ctx.fillStyle = "white";
    ctx.fillRect(0,0,width,height);
    ctx.drawImage(img,0,0,width,height);
    return ctx.getImageData(0,0,width,height).data;
  }
  const painted = await raster();
  const stencil = await raster(glyphStencil(svg));
  svg.querySelectorAll("text").forEach(off);
  const terminals = [], traces = [];
  for (const node of svg.querySelectorAll("rect,circle,ellipse,use,line,path,polyline")) {
    if (node.closest("defs,mask,clipPath,pattern,marker,symbol,filter")) continue;
    const css = getComputedStyle(node);
    if (css.visibility !== "visible" || css.display === "none" || Number(css.opacity) === 0) continue;
    const box = node.getBoundingClientRect();
    const x = box.x - origin.x, y = box.y - origin.y;
    const w = box.width, h = box.height;
    if (node.matches("rect,circle,ellipse,use")) {
      if (Math.min(w,h) < 8 || Math.max(w,h) > 120 || Math.max(w,h) > Math.min(w,h)*4.5 ||
          x < 0 || y < 0 || x+w > width || y+h > height) continue;
      terminals.push({node, rect: [x,y,w,h]});
    } else {
      if (css.stroke === "none" || css.strokeDasharray !== "none" || Number(css.strokeOpacity) === 0 ||
          Math.max(w,h) < 24 || /[zZ]/.test(node.getAttribute("d") || "")) continue;
      const matrix = node.getScreenCTM();
      if (!matrix) continue;
      const scale = css.vectorEffect === "non-scaling-stroke" ? 1 :
        Math.sqrt(Math.abs(matrix.a * matrix.d - matrix.b * matrix.c));
      const stroke = parseFloat(css.strokeWidth) * scale;
      if (!(stroke >= 2.5 && stroke <= 60)) continue;
      const length = node.getTotalLength();
      if (!Number.isFinite(length) || !length) continue;
      const at = fraction => {
        const p = node.getPointAtLength(length * fraction).matrixTransform(matrix);
        return [p.x-origin.x, p.y-origin.y];
      };
      traces.push({node, ends: [at(0), at(1)], samples: [.2,.35,.5,.65,.8].map(at)});
    }
    if (terminals.length + traces.length > 4096) throw new Error("Too many drawing elements");
  }

  const full = await raster();
  const contours = glyphContours(labels, stencil, painted, full, width, height);
  const changed = (other,x,y) => {
    if (!(x >= 0 && y >= 0 && x < width && y < height)) return false;
    const i = (Math.floor(y)*width + Math.floor(x))*4;
    return Math.max(...[0,1,2].map(n => Math.abs(full[i+n]-other[i+n]))) >= 20;
  };
  const rects = [], ends = [];
  for (const t of terminals) {
    t.style = t.node.getAttribute("style");
    off(t.node);
  }
  const withoutTerminals = await raster();
  for (const {node,rect,style} of terminals) {
    if (style === null) node.removeAttribute("style");
    else node.setAttribute("style",style);
    const [x,y,w,h] = rect;
    let hits = 0;
    for (let i=0; i<7; i++) for (let j=0; j<7; j++) {
      if (changed(withoutTerminals, x+w*(i+.5)/7, y+h*(j+.5)/7)) hits++;
    }
    if (hits >= 9) rects.push(rect.map(Math.round));
  }
  for (const {node} of traces) node.style.setProperty("stroke-opacity","0","important");
  const withoutTraces = await raster();
  for (const trace of traces) {
    if (trace.samples.filter(([x,y]) => changed(withoutTraces,x,y)).length < 2) continue;
    for (const [x,y] of trace.ends) {
      if (x>=0 && y>=0 && x<=width && y<=height) ends.push([Math.round(x),Math.round(y)]);
    }
  }
  return {terminals: rects, ends, contours};
}

// Keep font shaping, positions and transforms, including rotated text and tspans.
// The stencil is an unobstructed, unoutlined reference, never a replacement drawing.
function glyphStencil(svg) {
  const copy = svg.cloneNode(true);
  // Root backgrounds also paint when the SVG is decoded as an image.
  copy.style.setProperty("background", "white", "important");
  for (const shape of copy.querySelectorAll("rect,circle,ellipse,use,line,path,polygon,polyline")) {
    shape.style.setProperty("visibility", "hidden", "important");
  }
  for (const node of [copy, ...copy.querySelectorAll("g,text,tspan,textPath")]) {
    const set = (key, value) => node.style.setProperty(key, value, "important");
    for (const prop of ["clip-path","mask","filter"]) set(prop, "none");
    set("opacity", "1");
    if (node.matches("text,tspan,textPath")) {
      set("fill", "black");
      set("fill-opacity", "1");
      set("stroke", "none");
      set("text-shadow", "none");
    }
  }
  return copy;
}

// Count expected letter edges that survive in the actual image. A bright blob
// against dark copper has plenty of ink but no edges inside the letters.
function glyphContours(labels, stencil, painted, background, width, height) {
  const linear = Array.from({length: 256}, (_, n) =>
    n <= 10 ? n / 3294.6 : ((n / 255 + 0.055) / 1.055) ** 2.4);
  const lum = (p, i) => 0.05 + 0.2126*linear[p[i]] + 0.7152*linear[p[i+1]] + 0.0722*linear[p[i+2]];
  const ratio = (a,b) => Math.max(a,b) / Math.min(a,b);
  const directions = [[1,0],[-1,0],[0,1],[0,-1]];
  let budget = 32 * width * height;
  return labels.map(([,x,y,w,h,font]) => {
    let edges = 0, distinct = 0, strong = 0;
    // Allow antialiasing and a thin halo, stopping before the next glyph.
    const radius = Math.max(2, Math.min(8, Math.ceil(0.06*font)));
    for (let j = Math.max(0,Math.floor(y)); j < Math.min(y+h,height); j++) {
      for (let k = Math.max(0,Math.floor(x)); k < Math.min(x+w,width); k++) {
        if (--budget < 0) throw new Error("Contour measurement limit exceeded");
        const i = (j*width+k)*4;
        if (stencil[i] >= 128) continue;
        for (const [dx,dy] of directions) {
          const step = (dy*width+dx)*4;
          if (k+dx < 0 || k+dx >= width || j+dy < 0 || j+dy >= height || stencil[i+step] < 128) continue;
          edges++;
          const inner = k-dx >= 0 && k-dx < width && j-dy >= 0 && j-dy < height &&
            stencil[i-step] < stencil[i] ? i-step : i;
          const ink = lum(painted, inner);
          const changed = ratio(ink, lum(background, inner)) >= 1.1;
          let best = 1;
          for (let d=1; d<=radius; d++) {
            if (k+d*dx < 0 || k+d*dx >= width || j+d*dy < 0 || j+d*dy >= height) break;
            const outer = i+d*step;
            if (stencil[outer] < 128) break;
            const gap = lum(painted, outer);
            // Artwork beneath transparent or obscured type must not supply its edges.
            if (changed || ratio(gap, lum(background,outer)) >= 1.1) {
              best = Math.max(best, ratio(ink, gap));
            }
          }
          if (best >= 1.5) distinct++;
          if (best >= 3) strong++;
        }
      }
    }
    return [edges, distinct, strong];
  });
}
