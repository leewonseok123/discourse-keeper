// Copy the text of a post
async function copy(text) {
  try { await navigator.clipboard.writeText(text); return; } catch { /* some browsers refuse this for local pages */ }
  const box = document.body.appendChild(document.createElement("textarea"));
  box.value = text;
  box.select();
  document.execCommand("copy");
  box.remove();
}
const textOf = post => (post.querySelector(".typed") || post.querySelector(".said")).textContent.trim();

// Discord takes 2,000 characters in a message, and suggestions are often longer: one button for each part.
const DISCORD = 2000;
function inParts(text) {
  text = text.replace(/\[details="?([^\]"]*)"?[^\]]*\]/g, "\n**$1**\n").replace(/\[\/?(details|center|left|right|size|color|font|quote|spoiler)[^\]]*\]/gi, "").replace(/\n{3,}/g, "\n\n").trim();
  const parts = [];
  while (text.length > DISCORD) {
    const start = text.slice(0, DISCORD + 1), heading = start.lastIndexOf("\n#");
    const at = [heading, start.lastIndexOf("\n\n"), start.lastIndexOf("\n"), start.lastIndexOf(" ")].find(n => n > DISCORD / 3) ?? DISCORD;
    parts.push(text.slice(0, at).trim());
    text = text.slice(at).trim();
  }
  return [...parts, text];
}
each(".topic > article", post => {
  const text = textOf(post);
  if (text.length <= DISCORD || !post.querySelector(".copy")) return;
  const row = document.createElement("div");
  row.className = "parts";
  row.appendChild(document.createElement("span")).textContent = say("discord");
  inParts(text).forEach((part, i) => {
    const button = row.appendChild(document.createElement("button"));
    button.type = "button";
    button.textContent = i + 1;
    button.onclick = async () => { await copy(part); button.className = "used"; button.title = say("copied"); };
  });
  post.querySelector(".who").append(row);
});

document.addEventListener("click", async e => {
  const button = e.target.closest("button.copy");
  if (button) {
    await copy(textOf(button.closest("article")));
    button.textContent = say("copied");
    setTimeout(() => { button.textContent = say("copy"); }, 1500);
  }
  const hidden = e.target.closest(".spoiler:not(.shown), .spoiled:not(.shown)");
  if (hidden) { hidden.classList.add("shown"); e.preventDefault(); }
});
each(".spoiler, .spoiled", s => {
  s.tabIndex = 0;
  s.addEventListener("keydown", e => { if (e.key === "Enter") s.classList.add("shown"); });
});

// Go to a post by its number, or to the next one if it was deleted
const form = document.querySelector(".top form");
form?.addEventListener("submit", e => {
  e.preventDefault();
  const posts = [...document.querySelectorAll(".topic > article")], number = +form.elements[0].value;
  const post = posts.find(p => +p.id.slice(5) >= number) || posts.at(-1);
  location.hash = post.id;
  post.scrollIntoView();
});
