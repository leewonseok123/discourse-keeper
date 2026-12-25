const $ = id => document.getElementById(id), box = $("search"), table = $("topics"), body = table.tBodies[0], SHOWN = 100;
box.placeholder = say("search");
box.setAttribute("aria-label", say("search"));
const rows = [...body.rows].map(row => ({
  row, id: row.dataset.id, section: row.dataset.section, replied: "replied" in row.dataset, link: row.cells[0].querySelector("a"),
  title: row.cells[0].querySelector("a").textContent, words: (row.cells[0].textContent + " " + row.cells[1].textContent).toLowerCase(),
}));
const byId = new Map(rows.map(r => [r.id, r]));

// Titles and people: as you type
let query = [], run = 0;
function filter() {
  let shown = 0;
  for (const r of rows) {
    const fits = fitsChoice(r) && query.every(w => r.words.includes(w));
    r.row.hidden = !fits;
    shown += fits;
  }
  $("counts").hidden = !query.length && $("part")?.value !== "replied";
  $("inTopics").textContent = `${say("inTopics")}: ${shown}`;
  table.hidden = !shown;
}
const fitsChoice = r => (!$("section") || !$("section").value || r.section === $("section").value) && (!$("part") || !$("part").value || r.replied === ($("part").value === "replied"));

// Words in posts: the texts are in several files, which are read one after the other
const parts = +document.body.dataset.parts, read = [];
window.posts = found => {               // several may be on their way: a new search does not wait for an old one
  document.currentScript.arrived(found);
  document.currentScript.remove();      // or the page would hold on to the texts
};
const part = n => read[n] ??= new Promise((ok, no) => {
  const s = document.createElement("script");
  s.arrived = ok;
  s.src = `data/search/${n + 1}.js`;
  s.onerror = no;
  document.head.append(s);
});
async function searchPosts() {
  const mine = ++run, list = $("found"), note = $("inPosts");
  list.replaceChildren();
  $("more").hidden = true;
  const repliesOnly = $("part")?.value === "replied";
  list.hidden = note.hidden = !(query.length || repliesOnly) || !parts;
  if (list.hidden) return;
  let count = 0;
  const waiting = [];
  for (let n = 0; n < parts; n++) {
    note.textContent = say("searching", Math.round(100 * n / parts));
    const texts = await part(n);
    if (mine !== run) return;
    for (const [id, posts] of texts) {
      const topic = byId.get(String(id));
      if (!topic || !fitsChoice(topic)) continue;
      for (const [number, by, text] of posts) {
        const low = text.toLowerCase();
        if (!query.every(w => low.includes(w))) continue;
        if (++count <= SHOWN) list.append(result(topic, number, by, text, low)); else waiting.push([topic, number, by, text, low]);
      }
    }
    if (parts > 8) read[n] = undefined;         // a whole forum does not fit into memory at once
    await new Promise(requestAnimationFrame);
    if (mine !== run) return;
  }
  note.textContent = `${say("inPosts")}: ${new Intl.NumberFormat(LANGUAGE).format(count)}`;
  $("inPosts").onclick = () => { if (count) list.scrollIntoView(); };
  $("more").hidden = !waiting.length;
  $("more").onclick = () => { for (const w of waiting.splice(0, SHOWN)) list.append(result(...w)); $("more").hidden = !waiting.length; };
}
function result(topic, number, by, text, low) {
  const item = document.createElement("li"), link = document.createElement("a"), words = document.createElement("p"), who = document.createElement("span");
  link.href = topic.link.href.split("#")[0] + "#post_" + number;
  link.textContent = topic.title;
  who.className = "soft";
  who.textContent = ` ${by}, ${number}`;
  const at = query.length ? Math.max(0, Math.min(...query.map(w => low.indexOf(w))) - 80) : 0, cut = text.slice(at, at + 260);
  if (at) words.append("… ");
  mark(words, cut);
  if (at + 260 < text.length) words.append(" …");
  item.append(link, who, words);
  return item;
}
function mark(into, text) {
  const low = text.toLowerCase();
  for (let at = 0; at < text.length;) {
    const hits = query.map(w => [low.indexOf(w, at), w.length]).filter(h => h[0] >= 0).sort((a, b) => a[0] - b[0] || b[1] - a[1]);
    if (!hits.length || low.length !== text.length) { into.append(text.slice(at)); return; }
    const [start, length] = hits[0], m = document.createElement("mark");
    m.textContent = text.slice(start, start + length);
    into.append(text.slice(at, start), m);
    at = start + length;
  }
}
let pause;
function search() {
  query = box.value.toLowerCase().split(/\s+/).filter(Boolean);
  filter();
  clearTimeout(pause);
  pause = setTimeout(searchPosts, 250);
  history.replaceState(null, "", query.length ? "#" + encodeURIComponent(box.value.trim()) : location.pathname);
}
box.addEventListener("input", search);
each("select", s => s.addEventListener("change", search));

// Sorting
const order = new Intl.Collator(LANGUAGE, { numeric: true });
each("th", (head, column) => head.firstElementChild.addEventListener("click", () => {
  const up = head.getAttribute("aria-sort") ? head.getAttribute("aria-sort") === "descending" : column < 2;
  each("th", h => h.removeAttribute("aria-sort"));
  head.setAttribute("aria-sort", up ? "ascending" : "descending");
  const key = r => column > 1 ? +r.row.cells[column].dataset.v : r.row.cells[column].textContent;
  const sorted = rows.map(r => [key(r), r]).sort((a, b) => (up ? 1 : -1) * (column > 1 ? a[0] - b[0] : order.compare(a[0], b[0])));
  const all = document.createDocumentFragment();
  for (const s of sorted) all.append(s[1].row);
  body.append(all);
}));

if (location.hash.length > 1) {         // coming back from a topic: the search is still there
  try { box.value = decodeURIComponent(location.hash.slice(1)); search(); } catch { /* not a search */ }
}
