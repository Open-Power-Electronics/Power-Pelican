import {strict as assert} from "node:assert";
import {readFileSync} from "node:fs";
import {test} from "node:test";
import {runInNewContext} from "node:vm";

const source = readFileSync(new URL("../web/app.js", import.meta.url), "utf8");

// Drive the shipped handlers without a browser, a network connection or model data.
function fixture(models = [
  {model: "a/one", src: "1", attempt: 2, scores: [67, 81.3, 69.9], other_images: {1: "A1", 3: "A3"}},
  {model: "b/two", src: "2", attempt: 3, scores: [0, 40, 50], other_images: {1: "B1", 2: "B2"}}
], requestDrawing = () => new Promise(() => {})) {
  const controls = new Map();
  function get(id) {
    if (!controls.has(id)) {
      const element = new EventTarget();
      const classes = new Set();
      Object.assign(element, {
        style: {}, classList: {add: name => classes.add(name), remove: name => classes.delete(name),
          contains: name => classes.has(name)},
        setAttribute(name, value) { this[name] = value; },
        removeAttribute(name) { delete this[name]; },
        toggleAttribute(name, force) { this[name] = force; },
        focus() { context.document.activeElement = this; },
        querySelector: get, setPointerCapture() {},
        showModal() { this.open = true; }
      });
      controls.set(id, element);
    }
    return controls.get(id);
  }
  const runs = [1, 2, 3].map(i => {
    const run = get("run-" + i);
    run.querySelector = selector => get("run-" + i + "-" + selector);
    return run;
  });
  get("view-runs").querySelectorAll = () => runs;
  const canvas = get("canvas"), button = get("viewer-image");
  canvas.clientWidth = 360;
  canvas.getBoundingClientRect = () => ({left: 10, top: 100});
  canvas.scrollTo = (x, y) => {
    canvas.scrollLeft = Math.max(0, x);
    canvas.scrollTop = Math.max(0, y);
  };
  button.getBoundingClientRect = () => ({
    left: 10 - canvas.scrollLeft, top: 100 - canvas.scrollTop,
    width: parseFloat(button.style.width) || 360, height: parseFloat(button.style.height) || 240
  });
  const context = {
    models,
    document: {baseURI: "https://example.test/", getElementById: get, querySelectorAll: () => [],
      documentElement: {dataset: {gallery: "gallery.json"}}},
    window: new EventTarget(), location: {href: "https://example.test/"}, URL,
    fetch: url => url instanceof URL ? new Promise(() => {}) : requestDrawing(url)
  };
  runInNewContext(source + `
    rows = models;
    galleryItems = [{title:"Silkscreen", src:"A"}, {title:"Top copper", src:"B"},
      {title:"Inner copper 1", src:"C"}, {title:"Inner copper 2", src:"D"}, {title:"Bottom copper", src:"E"}, ...rows];
    expand(rows[0]);
  `, context);
  function pointer(type, id, x, y = 200) {
    button.dispatchEvent(Object.assign(new Event(type), {
      pointerType: "touch", pointerId: id, clientX: x, clientY: y
    }));
  }
  function swipe(x, end, y = 200) {
    pointer("pointerdown", 1, x);
    pointer("pointermove", 1, end, y);
    pointer("pointerup", 1, end, y);
  }
  const click = () => button.onclick({detail: 1, clientX: 190, clientY: 220});
  const key = (key, options = {}) => get("viewer").dispatchEvent(
    Object.assign(new Event("keydown", {cancelable: true}), {key, ...options}));
  return {get, canvas, button, pointer, swipe, click, runs, key, window: context.window,
    focused: () => context.document.activeElement,
    image: () => get("img").src, zoomed: () => button["aria-pressed"] === "true"};
}

test("the viewer opens on the best run and compares scores without changing the model preview", () => {
  const {runs, image, click, zoomed, swipe, get} = fixture();
  const selected = () => runs.findIndex(run => run["aria-pressed"] === "true") + 1;
  const best = () => runs.findIndex(run => !run.querySelector("small").hidden) + 1;
  assert.equal(get("view-runs").hidden, false);
  assert.deepEqual(runs.map(run => run.querySelector("strong").textContent), ["67.0", "81.3", "69.9"]);
  assert.deepEqual([image(), selected(), best()], ["1", 2, 2]);
  click();
  assert.equal(zoomed(), true);
  runs[2].onclick();
  assert.equal(zoomed(), false);
  assert.deepEqual([image(), selected(), best()], ["data:image/svg+xml;base64,A3", 3, 2]);
  assert.match(get("img").alt, /run 3, score 69.9/);
  swipe(300, 80);
  assert.deepEqual([image(), selected(), best()], ["2", 3, 3]);
  assert.equal(runs[0].querySelector("strong").textContent, "0.0");
  swipe(80, 260);
  assert.deepEqual([image(), selected(), best()], ["1", 2, 2]);
});

test("alternate drawings are requested on demand, shared and cannot overwrite a newer choice", async () => {
  const pending = Promise.withResolvers();
  const requests = [];
  const {image, key, get} = fixture([
    {model: "a/one", src: "winner", attempt: 2, scores: [10, 50, 20], other_images: {
      1: {url: "runs.json", key: "first"}, 3: {url: "runs.json", key: "third"}
    }}
  ], url => { requests.push(url); return pending.promise; });
  assert.deepEqual(requests, []);
  key("1");
  key("3");
  assert.equal(get("img")["aria-busy"], "true");
  assert.deepEqual(requests, ["runs.json"]);
  key("2");
  pending.resolve({ok: true, json: async () => ({first: "A1", third: "A3"})});
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(image(), "winner");
  key("3");
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(image(), "data:image/svg+xml;base64,A3");
  assert.equal(get("img")["aria-busy"], undefined);
  assert.deepEqual(requests, ["runs.json"]);
});

test("failed and out-of-date packs can be retried without displaying the wrong image", async () => {
  const replies = [{ok: false}, {ok: true, json: () => ({outdated: "BAD"})},
    {ok: true, json: () => ({expected: "OK"})}];
  const {image, key, get} = fixture([
    {model: "a/one", src: "winner", attempt: 2, scores: [10, 50, null],
      other_images: {1: {url: "runs.json", key: "expected"}}}
  ], async () => replies.shift());
  for (let i = 0; i < 2; i++) {
    key("1");
    await new Promise(resolve => setImmediate(resolve));
    assert.equal(image(), undefined);
    assert.match(get("img").alt, /unavailable/);
  }
  key("1");
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(image(), "data:image/svg+xml;base64,OK");
});

test("number keys select runs while arrows move to models or references", () => {
  const {get, image, key, focused, runs} = fixture();
  for (const options of [{ctrlKey: true}, {isComposing: true}, {keyCode: 229}]) key("1", options);
  assert.equal(image(), "1");
  key("1");
  assert.equal(image(), "data:image/svg+xml;base64,A1");
  assert.equal(focused(), runs[0]);
  key("2");
  assert.equal(image(), "1");
  assert.equal(focused(), runs[1]);
  key("ArrowRight");
  assert.equal(focused(), runs[2]);
  key("ArrowLeft");
  assert.equal(focused(), runs[1]);
  key("ArrowLeft");
  assert.equal(get("view-runs").hidden, true);
  assert.equal(focused(), get(".dismiss"));
  key("3");
  assert.equal(image(), "E");
  key("ArrowRight");
  assert.equal(get("view-runs").hidden, false);
  assert.equal(image(), "1");
});

test("missing drawings are disabled, pending scores stay unranked, single runs have no selector", () => {
  const {get, image, runs, key} = fixture([
    {model: "a/test", src: "second", attempt: 2, scores: [null, null, null], other_images: {3: "third"}},
    {model: "b/single", src: "single"}
  ]);
  assert.deepEqual(runs.map(run => run.disabled), [true, false, false]);
  assert.ok(runs.every(run => run.querySelector("small").hidden));
  assert.equal(runs[2].querySelector("strong").textContent, "—");
  key("1");
  assert.equal(image(), "second");
  key("3");
  assert.equal(image(), "data:image/svg+xml;base64,third");
  key("ArrowRight");
  assert.equal(image(), "single");
  assert.equal(get("view-runs").hidden, true);
});

test("the leaderboard count follows search matches and resets when cleared", () => {
  const {get} = fixture([{model: "a/one", src: "1", score: 0}, {model: "b/two", src: "2", score: null}]);
  get("rows").children = ["one alpha", "two beta"].map(search => ({dataset: {search}}));
  const filter = get("filter");
  for (const [query, expected] of [["", 2], ["BeTa two", 1], ["missing", 0], ["", 2]]) {
    filter.value = query;
    filter.oninput();
    assert.equal(get("counts").textContent, expected + " of 2");
    assert.equal(get("rows").children.filter(row => !row.hidden).length, expected);
    assert.equal(get("board-note").textContent.startsWith("No matching models"), expected === 0);
  }
});

test("the navigation backdrop follows the homepage scroll threshold", () => {
  const {window, get} = fixture();
  for (const y of [0, 8, 9, 300, 0]) {
    window.scrollY = y;
    window.dispatchEvent(new Event("scroll"));
    assert.equal(get("navigation")["data-scrolled"], y > 8);
  }
});

test("swipes wrap through silkscreen, four copper layers and models without activating tap zoom", () => {
  const {swipe, click, image, zoomed, get} = fixture();
  for (const expected of ["2", "A", "B", "C", "D", "E", "1"]) {
    swipe(300, 80);
    click();
    assert.equal(image(), expected);
    assert.equal(zoomed(), false);
  }
  swipe(80, 260);
  assert.equal(image(), "E");
  swipe(80, 260);
  assert.equal(image(), "D");
  swipe(260, 80);
  swipe(260, 80);
  assert.equal(image(), "1");
  get("gallery").hidden = true;
  swipe(80, 260);
  assert.equal(image(), "2");
});

test("short, diagonal and cancelled gestures never change drawings", () => {
  const {swipe, pointer, click, image, zoomed} = fixture();
  swipe(200, 178);
  swipe(280, 170, 320);
  pointer("pointerdown", 1, 300);
  pointer("pointercancel", 1, 60);
  click();
  assert.equal(image(), "1");
  assert.equal(zoomed(), false);
});

test("pinch follows the fingers, then one finger pans without changing drawings", () => {
  const {pointer, canvas, button, click, image, zoomed} = fixture();
  pointer("pointerdown", 1, 130);
  pointer("pointerdown", 2, 230);
  pointer("pointermove", 1, 80);
  pointer("pointermove", 2, 280);
  assert.equal(button.style.width, "720px");
  assert.equal(canvas.scrollLeft, 170);
  assert.equal(canvas.scrollTop, 100);
  pointer("pointerup", 1, 80);
  pointer("pointermove", 2, 180, 160);
  assert.equal(canvas.scrollLeft, 270);
  assert.equal(canvas.scrollTop, 140);
  pointer("pointerup", 2, 180, 160);
  click();
  assert.equal(zoomed(), true);
  assert.equal(image(), "1");
  pointer("pointerdown", 1, 190);
  pointer("pointerup", 1, 190);
  click();
  assert.equal(zoomed(), false);
  assert.equal(canvas.scrollLeft, 0);
});

test("pinch clamps, returns to fit and does not swipe on finger lift", () => {
  const {pointer, button, image, zoomed, swipe} = fixture();
  pointer("pointerdown", 1, 170);
  pointer("pointerdown", 2, 210);
  pointer("pointermove", 2, 480);
  assert.equal(button.style.width, "2160px");
  pointer("pointermove", 2, 195);
  pointer("pointerup", 2, 195);
  pointer("pointerup", 1, 40);
  assert.equal(zoomed(), false);
  assert.equal(image(), "1");
  swipe(260, 70);
  assert.equal(image(), "2");
});

test("zoomed drags stay on the drawing and resize resets the viewport", () => {
  const {click, swipe, image, window, zoomed} = fixture();
  click();
  swipe(290, 40);
  assert.equal(image(), "1");
  assert.equal(zoomed(), true);
  window.dispatchEvent(new Event("resize"));
  assert.equal(zoomed(), false);
  swipe(290, 40);
  assert.equal(image(), "2");
});
