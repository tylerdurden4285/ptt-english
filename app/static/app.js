// Fill in English for every .tr element that has none yet, a few lines per request.
const BATCH = 12, PARALLEL = 4;

async function post(items, long) {
  const r = await fetch("/api/translate", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ items, long }),
  });
  if (!r.ok) throw new Error(r.status);
  return (await r.json()).out;
}

async function fill(group, long) {
  try {
    const out = await post(group.map(el => el.dataset.zh), long);
    group.forEach((el, i) => {
      const en = el.querySelector(".en");
      el.removeAttribute("aria-busy");
      if (out[i] === null) {  // every model declined: say so and show the original
        el.classList.add("declined");
        const original = document.getElementById("body-zh");
        if (el.classList.contains("long") && original) original.closest("details").open = true;
        return;
      }
      en.textContent = out[i];
      if (el.closest(".lk")) { tidyBody(en); linkify(en); }
    });
  } catch {
    group.forEach(el => { el.classList.add("failed"); el.removeAttribute("aria-busy"); });
  }
}

async function run() {
  const pending = [...document.querySelectorAll(".tr[aria-busy]")];
  const jobs = [];
  const short = pending.filter(el => !el.classList.contains("long"));
  for (let i = 0; i < short.length; i += BATCH) jobs.push(() => fill(short.slice(i, i + BATCH), false));
  pending.filter(el => el.classList.contains("long")).forEach(el => jobs.unshift(() => fill([el], true)));
  const workers = Array.from({ length: PARALLEL }, async () => { while (jobs.length) await jobs.shift()(); });
  await Promise.all(workers);
}

// Disable a submit button while its form waits on the model or PTT.
document.addEventListener("submit", e => {
  const ask = e.target.dataset.confirm;
  if (ask && !confirm(ask)) { e.preventDefault(); return; }
  const b = e.target.querySelector("button[type=submit], button:not([type])");
  if (b) { b.disabled = true; b.dataset.label = b.textContent; b.textContent = b.dataset.busy || "Working…"; }
});
window.addEventListener("pageshow", () => document.querySelectorAll("button[disabled]").forEach(b => {
  b.disabled = false; if (b.dataset.label) b.textContent = b.dataset.label;
}));

// Links and pictures. PTT text is plain, so links are built as DOM nodes, never as HTML.
const URL_RE = /https?:\/\/[^\s<>"'）】」]+/g;
const IMG_RE = /\.(jpe?g|png|gif|webp|avif)(\?[^\s]*)?$/i;

function imageUrl(url) {
  try {
    const u = new URL(url);
    if (!/^https?:$/.test(u.protocol)) return null;
    if (IMG_RE.test(u.pathname + u.search)) return u.href;
    const m = /^(?:www\.|m\.)?imgur\.com$/.test(u.hostname) && /^\/([A-Za-z0-9]{5,8})$/.exec(u.pathname);
    return m ? `https://i.imgur.com/${m[1]}.jpg` : null;
  } catch { return null; }
}

function showPicture(src) {
  const box = document.getElementById("lightbox");
  const img = box.querySelector("img");
  img.referrerPolicy = "no-referrer";
  img.src = src;
  box.showModal();
}

function linkify(root) {
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  const nodes = [];
  while (walker.nextNode()) if (!walker.currentNode.parentElement.closest("a")) nodes.push(walker.currentNode);
  for (const node of nodes) {
    const text = node.nodeValue;
    if (!text.includes("http")) continue;
    const frag = document.createDocumentFragment();
    let last = 0;
    for (const m of text.matchAll(URL_RE)) {
      const url = m[0].replace(/[.,;:!?)\]]+$/, "");
      frag.append(text.slice(last, m.index));
      const a = document.createElement("a");
      a.className = "link"; a.href = url; a.textContent = url;
      a.target = "_blank"; a.rel = "noopener noreferrer";
      const img = imageUrl(url);
      if (img) { a.dataset.img = img; a.title = "Open picture"; }
      frag.append(a);
      last = m.index + url.length;
    }
    frag.append(text.slice(last));
    node.replaceWith(frag);
  }
}

function buildGallery() {
  const gallery = document.getElementById("gallery"), source = document.getElementById("body-zh");
  if (!gallery || !source) return;
  const seen = new Set();
  for (const m of source.textContent.matchAll(URL_RE)) {
    const img = imageUrl(m[0].replace(/[.,;:!?)\]]+$/, ""));
    if (!img || seen.has(img)) continue;
    seen.add(img);
    const b = document.createElement("button");
    b.type = "button"; b.className = "thumb"; b.dataset.img = img; b.setAttribute("aria-label", "Open picture " + seen.size);
    const i = document.createElement("img");
    i.src = img; i.loading = "lazy"; i.referrerPolicy = "no-referrer"; i.alt = "";
    i.addEventListener("error", () => {  // a picture the host refuses becomes a plain link, so it is never lost
      const a = document.createElement("a");
      a.className = "link small"; a.href = img; a.target = "_blank"; a.rel = "noopener noreferrer";
      a.textContent = "Picture did not load: " + img;
      b.replaceWith(a);
    });
    b.append(i); gallery.append(b);
  }
}

document.addEventListener("click", e => {
  if (e.target.closest("[data-back]")) { history.back(); return; }
  const t = e.target.closest("[data-img]");
  if (t) { e.preventDefault(); showPicture(t.dataset.img); return; }
  const box = document.getElementById("lightbox");
  if (e.target === box) box.close();  // click on the dimmed area, for browsers without closedby
});

// The English body drops picture links that already show as thumbnails under it.
const shown = new Set();
function tidyBody(en) {
  if (!en.closest(".body-en") || !shown.size) return;
  const text = en.textContent.replace(URL_RE, u => shown.has(imageUrl(u.replace(/[.,;:!?)\]]+$/, ""))) ? "" : u);
  en.textContent = text.replace(/[ \t]+\n/g, "\n").replace(/\n{3,}/g, "\n\n").trim();
}

buildGallery();
document.querySelectorAll(".gallery [data-img]").forEach(b => shown.add(b.dataset.img));
document.querySelectorAll(".body-en .en:not(:empty)").forEach(tidyBody);
document.querySelectorAll(".lk").forEach(linkify);
run();

// Category filter on the Categories page.
const catFilter = document.getElementById("catfilter");
if (catFilter) catFilter.addEventListener("input", () => {
  const q = catFilter.value.trim().toLowerCase();
  let shown = 0;
  for (const li of document.querySelectorAll("#cats > li")) {
    const en = li.querySelector(".en")?.textContent || "";
    const hit = !q || (li.dataset.k + " " + en).toLowerCase().includes(q);
    li.hidden = !hit; shown += hit;
  }
  document.getElementById("nomatch").hidden = shown > 0;
});
