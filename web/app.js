"use strict";

const $ = id => document.getElementById(id);
const clone = id => $(id).content.firstElementChild.cloneNode(true);
const viewer = $("viewer");
let rows = [];
let galleryItems = [];
let currentDrawing;
let round;
let copyTimer;

const providers = {
  "bytedance-seed": "ByteDance", amazon: "Amazon", anthropic: "Anthropic", deepseek: "DeepSeek", google: "Google",
  meta: "Meta", minimax: "MiniMax", mistralai: "Mistral", moonshotai: "Moonshot AI",
  openai: "OpenAI", qwen: "Qwen", stepfun: "StepFun", tencent: "Tencent",
  "x-ai": "SpaceXSI", xiaomi: "Xiaomi", "z-ai": "Z.ai"
};

function modelLabel(model) {
  const name = model.split("/").pop();
  // Keep the API ID available in tooltips, the viewer and downloads.
  if (model === "bytedance-seed/seed-2-1-turbo") return "Doubao Seed 2.1 Turbo";
  if (name === "mistral-large-4-0") return "Mistral Large 4";
  if (name === "mimo-v2.6-pro") return "MiMo-V2.6-Pro";
  if (!/^(claude|gpt|gemini|grok|qwen\d|deepseek|kimi|minimax|glm|muse|mistral|hy4|step|ergo)\b/.test(name)) return name;
  return name.split("-").map(word => {
    if (word === "gpt" || word === "glm" || /^\d+b$|^a\d+b$/.test(word)) return word.toUpperCase();
    if (Object.hasOwn(providers, word)) return providers[word];
    return word.charAt(0).toUpperCase() + word.slice(1);
  }).join(" ").replace(/^GPT (?=\d)/, "GPT-");
}

function showModel(element, model) {
  const provider = model.slice(0, Math.max(0, model.lastIndexOf("/")));
  element.title = model;
  element.textContent = modelLabel(model);
  if (provider) {
    element.append(textElement("small", Object.hasOwn(providers, provider) ? providers[provider] : provider));
  }
}

// The local API includes the SVGs. Static exports reference small, versioned JSON files.
const svgSource = data => typeof data === "string" ? "data:image/svg+xml;base64," + data : data;
const packs = new Map();
const requested = new WeakMap();

async function drawingSource({url, key}) {
  if (!packs.has(url)) {
    const request = fetch(url).then(response => {
      if (!response.ok) throw new Error("Missing drawings");
      return response.json();
    }).catch(error => {
      packs.delete(url);
      throw error;
    });
    packs.set(url, request);
  }
  const images = await packs.get(url);
  if (typeof images[key] !== "string") {
    packs.delete(url);
    throw new Error("Drawing version mismatch");
  }
  return svgSource(images[key]);
}

async function showImage(img, source, download) {
  requested.set(img, source);
  let src = source;
  if (typeof source !== "string") {
    // The viewer reuses one image for all models and attempts, even during a slow fetch.
    img.removeAttribute("src");
    img.setAttribute("aria-busy", "true");
    try {
      src = await drawingSource(source);
    } catch {
      if (requested.get(img) === source) {
        img.alt = "Drawing unavailable. Reopen to retry.";
        img.removeAttribute("aria-busy");
      }
      return;
    }
    if (requested.get(img) !== source) return;
  }
  img.removeAttribute("aria-busy");
  img.src = src;
  if (download) {
    download.href = src;
    download.hidden = false;
  }
}

const nearby = typeof IntersectionObserver === "function" && new IntersectionObserver(entries => {
  for (const {target, isIntersecting} of entries) {
    if (!isIntersecting) continue;
    nearby.unobserve(target);
    showImage(target, requested.get(target));
  }
}, {rootMargin: "160px 0px"});

function thumbnail(img, source) {
  if (!nearby) return showImage(img, source);
  requested.set(img, source);
  nearby.observe(img);
}

function artwork(row, caption = false, download) {
  const button = clone("artwork");
  const img = button.querySelector("img");
  if (caption) {
    thumbnail(img, row.src);
    showModel(button.querySelector(".model"), row.model);
    const rank = button.querySelector(".gallery-rank");
    if (row.rank != null) rank.textContent = "#" + String(row.rank).padStart(2, "0");
    else rank.remove();
  } else {
    showImage(img, row.src, download);
    button.querySelector(".caption").remove();
  }
  button.setAttribute("aria-label", "Enlarge " + modelLabel(row.model) + (caption && row.rank ? ", rank " + row.rank : ""));
  button.onclick = () => expand(row);
  return button;
}

function attachPreview(item, row) {
  item.addEventListener("toggle", () => {
    const preview = item.querySelector(".preview");
    if (item.open && (!preview.firstChild || !preview.querySelector("img").hasAttribute("src"))) {
      preview.replaceChildren(artwork(row, false, item.querySelector(".download")));
    }
    const label = item.querySelector(".view span");
    if (label) label.textContent = item.open ? "Close" : "View";
  });
}

function result(row) {
  const item = clone("entry");
  item.querySelector(".rank").textContent = row.rank ?? "—";
  item.classList.toggle("first", row.rank === 1);
  showModel(item.querySelector(".model"), row.model);
  thumbnail(item.querySelector(".artist img"), row.src);
  const name = item.querySelector(".model");
  item.dataset.search = [row.model, name.firstChild.textContent, name.querySelector("small")?.textContent]
    .join(" ").toLowerCase();
  const score = item.querySelector(".score");
  if (row.score != null) {
    const bar = document.createElement("meter");
    bar.max = 100;
    bar.value = row.score;
    bar.setAttribute("aria-hidden", "true");
    const maximum = document.createElement("small");
    maximum.textContent = "/100";
    score.append(bar, formatScore(row.score), maximum);
  } else {
    score.textContent = "Not scored";
    score.classList.add("empty");
  }
  const link = item.querySelector(".download");
  link.download = row.model.replace(/[^\w.-]/g, "-") + ".svg";
  link.hidden = true;
  item.querySelector(".breakdown").href = "#scoring/" + encodeURIComponent(row.model);
  item.querySelector(".breakdown").hidden = !row.review && !row.code;
  attachPreview(item, row);
  return item;
}

function filterBoard() {
  const terms = $("filter").value.trim().toLowerCase().split(/\s+/);
  let matches = 0;
  for (const item of $("rows").children) {
    item.hidden = !terms.every(term => item.dataset.search.includes(term));
    if (!item.hidden) matches++;
  }
  $("counts").textContent = matches + " of " + rows.length;
  const hasScores = rows.some(row => row.score != null);
  $("board-note").textContent = !matches ? "No matching models. Try another name or clear the search." :
    !hasScores ? "Models are listed alphabetically until scores are available." : "";
}

function textElement(tag, value) {
  const element = document.createElement(tag);
  element.textContent = value;
  return element;
}

const formatScore = value => value == null ? "—" : value.toFixed(1);

function criteriaRows(target, parts, max) {
  $(target).replaceChildren(...parts.map(part => {
    const row = textElement("li", part.label);
    const bar = document.createElement("meter");
    bar.max = max;
    bar.value = part.max;
    bar.setAttribute("aria-hidden", "true");
    const number = textElement("span", part.max);
    number.setAttribute("aria-label", part.max + " points");
    row.append(bar, number);
    return row;
  }));
}

function detailBlock(title, score, maximum, checks) {
  const block = document.createElement("section");
  const heading = textElement("h3", title);
  heading.append(textElement("span", score + " / " + maximum));
  block.append(heading);
  for (const check of checks) {
    const line = document.createElement("div");
    line.className = "check";
    line.append(textElement("strong", check.label), textElement("span", check.score + " / " + check.max));
    if (check.detail) line.append(textElement("small", check.detail));
    block.append(line);
  }
  return block;
}

function renderEvidence(item, row, data) {
  const evidence = item.querySelector(".evidence");
  if (row.scores) {
    const trial = document.createElement("section");
    trial.className = "attempts";
    trial.setAttribute("aria-label", "Attempt totals out of 100");
    row.scores.forEach((score, i) => {
      const current = i + 1 === row.attempt;
      const line = document.createElement("div");
      if (current) line.className = "selected";
      line.append(textElement("span", "Run " + (i + 1) + (current && score != null ? " · Best" : "")),
        textElement("strong", formatScore(score)));
      if (score == null) line.title = "No complete score";
      trial.append(line);
    });
    item.querySelector(".sample").insertBefore(trial, item.querySelector(".comment"));
  }
  if (row.code) {
    row.code.groups.forEach((group, i) => {
      const part = data.code_criteria[i];
      evidence.append(detailBlock(part.label, group.score, part.max, group.checks));
    });
  } else {
    evidence.append(textElement("p", "Local measurements are unavailable for this drawing."));
  }
  const comment = item.querySelector(".comment");
  if (row.review) {
    const raw = data.criteria.map((part, i) => ({...part, score: row.review.points[i]}));
    const section = detailBlock(modelLabel(row.review.judge), row.review.score, 100, raw);
    section.title = row.review.judge;
    section.querySelector("h3 span").prepend("Raw ");
    section.append(textElement("p", row.review.comment));
    comment.append(section);
  } else {
    comment.append(textElement("p", "No visual review is available for this drawing."));
  }
}

function renderScoring(data) {
  const {criteria, weights} = data;
  $("code-share").textContent = weights.code + "%";
  $("visual-share").textContent = weights.visual + "%";
  const judges = [...new Set(rows.filter(r => r.review).map(r => r.review.judge))];
  const judgeName = judges.length === 1 ? modelLabel(judges[0]) : "Vision model";
  $("judge-text").textContent = criteria.length ?
    judgeName + " · Raw score × " + (weights.visual / 100).toFixed(2) : "Visual criteria unavailable";
  const visual = criteria.map(part => ({label: part.label, max: part.max * weights.visual / 100}));
  const scale = Math.max(...[...data.code_criteria, ...visual].map(part => part.max));
  criteriaRows("code-criteria", data.code_criteria, scale);
  criteriaRows("criteria", visual, scale);

  const headings = ["Model", "Code / " + weights.code, "Visual / " + weights.visual, "Total"];
  $("review-head").replaceChildren(...headings.map(label => textElement("span", label)));
  $("reviews").replaceChildren(...rows.map(row => {
    const item = clone("critique");
    item.id = "scoring/" + encodeURIComponent(row.model);
    showModel(item.querySelector(".model"), row.model);
    const total = item.querySelector(".total");
    total.textContent = formatScore(row.score);
    total.setAttribute("aria-label", row.score == null ? "Not scored" : "Total " + formatScore(row.score));
    for (const [label, value, max] of [["Code", row.code?.score, weights.code], ["Visual", row.visual, weights.visual]]) {
      const points = formatScore(value);
      const field = textElement("span", points);
      field.className = "points";
      field.setAttribute("aria-label", label + " " + points + " of " + max);
      field.prepend(textElement("small", label));
      field.append(textElement("small", "/" + max));
      total.before(field);
    }
    item.addEventListener("toggle", () => {
      if (item.open && !item.querySelector(".evidence").firstChild) renderEvidence(item, row, data);
    });
    attachPreview(item, row);
    return item;
  }));
}

function display(data) {
  const select = $("sets");
  select.replaceChildren();
  for (const [i, group] of data.sets.entries()) {
    const count = group.count + (group.count === 1 ? " model" : " models");
    select.add(new Option("Round " + (data.sets.length - i) + " · " + count, group.id));
    if (group.id === data.set) {
      $("prompt").textContent = group.prompt;
      $("selection-method").textContent = group.attempts > 1
        ? "Best of " + group.attempts + " attempts per model" : "One SVG per model";
    }
  }
  select.value = data.set;
  select.hidden = data.sets.length < 2;
  rows = data.rows.map(row => ({...row, src: svgSource(row.image)}));
  round = data;
  $("status").hidden = true;
  route();
}

function renderGallery() {
  const prompt = $("prompt").textContent;
  const hasReference = /\bLMR71915F?\b/i.test(prompt) && /\bfly[- ]?buck\b/i.test(prompt) &&
    /\bdual[- ]output\b/i.test(prompt) && /\b(?:two|2)[- ]layer\b/i.test(prompt);
  const drawings = rows.map(row => artwork(row, true));
  galleryItems = rows;
  if (hasReference) {
    const guide = clone("ti-guide");
    const board = guide.querySelector(".board-name").textContent;
    const references = Array.from(guide.querySelectorAll("button"), button => {
      const image = button.querySelector("img");
      const title = board + " · " + button.querySelector("span").textContent;
      const reference = {title, src: image.src, alt: image.alt};
      button.onclick = () => expand(reference);
      return reference;
    });
    drawings.unshift(guide);
    galleryItems = [...references, ...rows];
  }
  $("gallery").replaceChildren(...drawings);
}

function showStatus(message) {
  $("status").hidden = false;
  $("status").querySelector("p").textContent = message;
  $("retry").hidden = false;
  $("heading").hidden = true;
  $("leaderboard").hidden = true;
  $("gallery").hidden = true;
  $("scoring").hidden = true;
  round = null;
}

function changeRound(group) {
  const url = new URL(location.href);
  if (group) url.searchParams.set("set", group);
  else url.searchParams.delete("set");
  if (url.hash.startsWith("#scoring/")) url.hash = "#scoring";
  location.assign(url.href);
}

async function load(group) {
  try {
    const url = new URL(document.documentElement.dataset.gallery, document.baseURI);
    if (group && url.pathname.endsWith("/api/gallery")) url.searchParams.set("set", group);
    const response = await fetch(url);
    const data = response.ok ? await response.json() : null;
    if (group && (response.status === 404 || (data && data.set !== group))) {
      showStatus("This prompt is no longer available. Reload to see the latest drawings.");
      $("retry").onclick = () => changeRound(null);
      return;
    }
    if (!data) throw new Error();
    if (data.rows.length) display(data);
    else showStatus("No completed online drawings yet.");
  } catch {
    showStatus("Unable to load the results.");
  }
}

function viewerItems() {
  return $("gallery").hidden ? rows : galleryItems;
}

const resetDrawing = bindDrawingGestures($("canvas"), $("viewer-image"), step);
const runPicker = $("view-runs");
const runButtons = Array.from(runPicker.querySelectorAll("button"));

// The enlarged image can change without altering the ranked entry or its download.
function showRun(run, moveFocus = false) {
  const item = currentDrawing;
  const alternate = run !== item.attempt;
  if (alternate && !item.other_images?.[run]) return;
  resetDrawing();
  if (!runPicker.hidden) {
    runButtons.forEach((button, i) => button.setAttribute("aria-pressed", String(run === i + 1)));
  }
  const img = $("canvas").querySelector("img");
  const suffix = run ? ", run " + run + ", score " + formatScore(item.scores[run - 1]) : "";
  img.alt = item.model ? "PCB layout by " + modelLabel(item.model) + suffix : item.alt;
  showImage(img, alternate ? svgSource(item.other_images[run]) : item.src);
  if (moveFocus) {
    const target = runPicker.hidden ? viewer.querySelector(".dismiss") : runButtons[run - 1];
    target.focus({preventScroll: true});
  }
}

runButtons.forEach((button, i) => { button.onclick = () => showRun(i + 1); });

function expand(item) {
  const runFocused = runButtons.includes(document.activeElement);
  currentDrawing = item;
  $("view-title").textContent = item.model ? modelLabel(item.model) : item.title;
  $("view-title").title = item.model || item.alt;
  runPicker.hidden = !item.scores;
  if (item.scores) {
    runButtons.forEach((button, i) => {
      const score = item.scores[i];
      const winner = i + 1 === item.attempt;
      button.disabled = !winner && !item.other_images[i + 1];
      button.querySelector("strong").textContent = formatScore(score);
      button.querySelector("small").hidden = !winner || score == null;
    });
  }
  showRun(item.attempt, runFocused);
  if (!viewer.open) viewer.showModal();
}

function bindDrawingGestures(canvas, button, onSwipe) {
  const touches = new Map();
  let scale = 1;
  let drag, pinch;
  let moved = false;

  function fit() {
    scale = 1;
    button.style.width = button.style.height = "";
    button.setAttribute("aria-pressed", "false");
    canvas.classList.remove("zoomed");
    canvas.scrollTo(0, 0);
  }

  // Store the point under the fingers in fitted image coordinates. The dialog
  // itself can grow and re-center as the image gets taller on a phone.
  function anchor(x, y) {
    const box = button.getBoundingClientRect();
    return {x: (x - box.left) / scale, y: (y - box.top) / scale,
      width: box.width / scale, height: box.height / scale, scale};
  }

  function magnify(start, factor, x, y) {
    if (factor <= 1.01) return fit();
    scale = Math.min(factor, 6);
    button.style.width = start.width * scale + "px";
    button.style.height = start.height * scale + "px";
    button.setAttribute("aria-pressed", "true");
    canvas.classList.add("zoomed");
    const box = canvas.getBoundingClientRect();
    canvas.scrollTo(start.x * scale - (x - box.left), start.y * scale - (y - box.top));
  }

  function pair() {
    const [a, b] = touches.values();
    return {x: (a.clientX + b.clientX) / 2, y: (a.clientY + b.clientY) / 2,
      distance: Math.hypot(a.clientX - b.clientX, a.clientY - b.clientY)};
  }

  function startGesture(canSwipe) {
    if (touches.size === 1) {
      const point = touches.values().next().value;
      pinch = null;
      drag = {x: point.clientX, y: point.clientY, left: canvas.scrollLeft, top: canvas.scrollTop, canSwipe};
    } else {
      moved = true;
      drag = null;
      const {x, y, distance} = pair();
      pinch = {...anchor(x, y), distance: Math.max(distance, 1)};
    }
  }

  button.addEventListener("pointerdown", event => {
    if (!touches.size) moved = false;
    if (event.pointerType !== "touch") return;
    button.setPointerCapture(event.pointerId);
    touches.set(event.pointerId, event);
    startGesture(scale === 1);
  });

  button.addEventListener("pointermove", event => {
    if (!touches.has(event.pointerId)) return;
    touches.set(event.pointerId, event);
    if (touches.size > 2) return;
    if (pinch) {
      const {x, y, distance} = pair();
      magnify(pinch, pinch.scale * distance / pinch.distance, x, y);
      return;
    }
    const dx = event.clientX - drag.x, dy = event.clientY - drag.y;
    if (Math.hypot(dx, dy) > 8) moved = true;
    if (scale > 1 && moved) canvas.scrollTo(drag.left - dx, drag.top - dy);
  });

  function finish(event) {
    if (!touches.delete(event.pointerId)) return;
    if (event.type !== "pointerup") moved = true;
    // Remaining fingers may continue a pinch or pan, never a swipe.
    if (touches.size) return startGesture(false);
    const {x, y, canSwipe} = drag;
    drag = null;
    const dx = event.clientX - x, dy = event.clientY - y;
    if (Math.hypot(dx, dy) > 8) moved = true;
    const threshold = Math.min(80, Math.max(40, canvas.clientWidth * 0.14));
    if (event.type === "pointerup" && canSwipe && Math.abs(dx) >= threshold && Math.abs(dx) > Math.abs(dy) * 1.4) {
      onSwipe(dx < 0 ? 1 : -1);
    }
  }
  for (const type of ["pointerup", "pointercancel", "lostpointercapture"]) {
    button.addEventListener(type, finish);
  }

  button.onclick = event => {
    // Touch browsers can still synthesize a click after a captured gesture.
    if (event.detail && moved) return;
    if (scale > 1) return fit();
    const box = button.getBoundingClientRect();
    const x = event.detail ? event.clientX : box.left + box.width / 2;
    const y = event.detail ? event.clientY : box.top + box.height / 2;
    magnify(anchor(x, y), Math.max(1.75, 1400 / box.width), x, y);
  };

  function reset() {
    if (touches.size) moved = true;
    touches.clear();
    drag = pinch = null;
    fit();
  }
  return reset;
}

function step(offset) {
  const items = viewerItems();
  if (items.length < 2) return;
  const index = items.indexOf(currentDrawing);
  expand(items[(index + offset + items.length) % items.length]);
}
viewer.addEventListener("keydown", event => {
  if (event.isComposing || event.keyCode === 229 || event.altKey || event.ctrlKey || event.metaKey) return;
  if (!runPicker.hidden && /^[123]$/.test(event.key)) {
    event.preventDefault();
    showRun(Number(event.key), true);
    return;
  }
  if ($("canvas").classList.contains("zoomed") || viewerItems().length < 2) return;
  if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
  event.preventDefault();
  step(event.key === "ArrowLeft" ? -1 : 1);
});
viewer.querySelector(".dismiss").onclick = () => viewer.close();
viewer.addEventListener("click", event => {
  if (event.target !== viewer) return;
  const box = viewer.getBoundingClientRect();
  if (event.clientX < box.left || event.clientX > box.right ||
      event.clientY < box.top || event.clientY > box.bottom) viewer.close();
});
viewer.addEventListener("close", resetDrawing);
window.addEventListener("resize", () => { if (viewer.open) resetDrawing(); });
$("sets").onchange = () => changeRound($("sets").value);
$("retry").onclick = () => location.reload();
$("filter").oninput = filterBoard;
$("copy").onclick = async () => {
  const label = $("copy").querySelector("span");
  clearTimeout(copyTimer);
  try {
    await navigator.clipboard.writeText($("prompt").textContent);
    label.textContent = "Copied";
  } catch {
    const range = document.createRange();
    range.selectNodeContents($("prompt"));
    window.getSelection().removeAllRanges();
    window.getSelection().addRange(range);
    label.textContent = "Text selected";
  }
  copyTimer = setTimeout(() => { label.textContent = "Copy"; }, 2000);
};

const pages = {leaderboard: "Leaderboard", gallery: "Gallery", scoring: "Scoring"};

const navigation = $("navigation");
function updateNavigation() {
  navigation.toggleAttribute("data-scrolled", window.scrollY > 8);
}
window.addEventListener("scroll", updateNavigation, {passive: true});
updateNavigation();

function route() {
  if (!round) return;
  if (viewer.open) viewer.close();
  const key = location.hash.slice(1);
  const page = key === "scoring" || key.startsWith("scoring/") ? "scoring" :
    key === "gallery" || key === "all" ? "gallery" : "leaderboard";

  if (page === "leaderboard" && !$("rows").firstChild) {
    $("filter").value = "";
    $("rows").replaceChildren(...rows.map(result));
    filterBoard();
  }
  if (page === "gallery" && !$("gallery").firstChild) renderGallery();
  if (page === "scoring" && !$("reviews").firstChild) renderScoring(round);
  const review = key.startsWith("scoring/") && $(key);

  for (const name of Object.keys(pages)) $(name).hidden = name !== page;
  for (const link of document.querySelectorAll("a.nav-link")) {
    if (link.hash === "#" + page) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  document.title = pages[page] + " · Power-Pelican · OpenPE";
  $("heading").hidden = false;
  $("page-title").textContent = pages[page];
  $("method-summary").hidden = page === "scoring";
  $("prompt-line").hidden = page === "scoring";
  $("score-note").hidden = page !== "scoring";
  $("top-link").href = "#" + page;

  if (review) {
    review.open = true;
    review.querySelector("summary").focus({preventScroll: true});
    review.scrollIntoView({block: "start", behavior: "instant"});
  } else {
    window.scrollTo({top: 0, behavior: "instant"});
  }
}

// Re-selecting a page returns to its title, even when the fragment did not change.
for (const link of document.querySelectorAll("nav a[href^='#'], #top-link")) {
  link.addEventListener("click", event => {
    if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey || link.hash !== location.hash) return;
    event.preventDefault();
    window.scrollTo({top: 0, behavior: "instant"});
    $("page-title").focus({preventScroll: true});
  });
}
window.addEventListener("hashchange", route);
load(new URL(location.href).searchParams.get("set"));
