// A prep sheet's tools: the backup-model note, copying it as text, saving it as a PDF,
// cleaning its HTML before it's shown, and how its outside links open.
// Loaded after app.js (see its top for the order of the page's scripts).

// ----- A sheet's tools -----

// When a backup AI model wrote part of the sheet, say so at its top, not only in the
// Reliability notes at its end. A warning with an icon, a signal word,
// and a warning color is noticed far more (Ebert et al. 2022: about 65% more protective
// action); it shows only when it happened, which is rare, so people don't learn to skip it.
const BACKUP_NOTE = "The main AI model was down";

function showBackupNote(brief) {
  const line = [...brief.querySelectorAll("li")].find((item) =>
    item.textContent.startsWith(BACKUP_NOTE),
  );
  if (!line) return;
  const note = element("p", "backup-note");
  note.setAttribute("role", "note");
  const message = element("span");
  message.append(
    element("strong", "", "Note: "),
    `${line.textContent.trim()} Check its facts against the linked sources with extra care.`,
  );
  const icon = element("span", "backup-icon", "⚠");
  icon.setAttribute("aria-hidden", "true"); // "Note:" says it in words
  note.append(icon, message);
  const firstSection = brief.querySelector(":scope > h2");
  brief.insertBefore(note, firstSection);
}

// The sheet as readable text for an email or a doc: no "**" or "##".
// Headings stay on lines of their own, bullets become "•", citations [1] and the source
// list stay, so every fact can still be checked.
function briefAsText(markdown) {
  return markdown
    .split("\n")
    .map((line) =>
      line
        .replace(/^#{1,6}\s+/, "")
        .replace(/^(\s*)[-*]\s+/, "$1• ")
        .replace(/\*\*([^*]+)\*\*/g, "$1")
        .replace(/(^|\s)_([^_]+)_(?=\s|$|[.,;:])/g, "$1$2")
        .replace(/\s+$/, ""),
    )
    .join("\n")
    .replace(/\n{3,}/g, "\n\n")
    .trim();
}

// Prints only the prep sheet (style.css, "@media print"); browsers name the PDF after the
// page title, so it is "FirmFinds_<Company>_<Role>" while printing
// ("FirmFinds_Notion_Software_Engineer.pdf").
function printBrief(company) {
  const title = document.title;
  document.title = `FirmFinds_${company.replace(/[^\p{L}\p{N}]+/gu, "_").replace(/^_|_$/g, "")}`;
  document.body.classList.add("printing-brief");
  window.addEventListener(
    "afterprint",
    () => {
      document.title = title;
      document.body.classList.remove("printing-brief");
    },
    { once: true },
  );
  window.print();
}

// The two buttons every prep sheet has: its PDF (the browser's own "Save as PDF")
// and its text for an email or a doc.
function downloadButton(name) {
  const download = element("button", "primary", "Download PDF");
  download.type = "button";
  download.addEventListener("click", () => printBrief(name));
  return download;
}

function copyTextButton(markdown) {
  const copy = element("button", "", "Copy text");
  copy.type = "button";
  copy.addEventListener("click", async () => {
    try {
      const markdownWanted = setting("copy_format") === "markdown"; // Settings → Copy text as
      await navigator.clipboard.writeText(markdownWanted ? markdown.trim() : briefAsText(markdown));
      copy.textContent = "Copied ✓";
      setTimeout(() => (copy.textContent = "Copy text"), 2000);
    } catch {
      // e.g. a browser that blocks clipboard access: stays until it's tried again
      copy.textContent = COPY_FAILED;
    }
  });
  return copy;
}

// What a sheet's HTML may hold: the tags, attributes, and classes the server writes
// (SAFE_TAGS and SAFE_CLASSES in web/sheet_html.py; tests/web/test_same_in_both.py checks
// they match). The server already sends only these, but a saved sheet keeps the HTML made
// the day it was saved, in the account or in this browser, so a later fix on the server
// never reaches it. Every sheet is cleaned here too, just before it is shown.
const BRIEF_TAGS = {
  A: ["href", "target", "rel", "class", "title", "data-source", "data-quote"],
  BUTTON: ["type", "class", "data-copy", "data-tip"],
  SPAN: ["class", "tabindex", "data-tip"],
  STRONG: ["class", "tabindex", "data-tip"],
  LI: ["id"],
  OL: ["class"],
};
for (const tag of "BLOCKQUOTE BR CODE EM H1 H2 H3 H4 H5 H6 HR P PRE UL".split(" "))
  BRIEF_TAGS[tag] = [];
const BRIEF_CLASSES = new Set(
  (
    "citation copy partly-mark source-details source-number sources tag " +
    "tone-confirmed tone-info tone-neutral tone-problem tone-caution tone-ai"
  ).split(" "),
);
const BRIEF_VALUES = {
  href: (value) => /^https:\/\//.test(value),
  target: (value) => value === "_blank",
  rel: (value) => value === "noopener noreferrer",
  class: (value) => value.split(/\s+/).every((name) => BRIEF_CLASSES.has(name)),
  id: (value) => /^src-\d+$/.test(value),
  type: (value) => value === "button",
  tabindex: (value) => value === "0",
  "data-source": (value) => /^\d+$/.test(value),
};

// The sheet's HTML as page content holding only what a sheet is made of. It is read into a
// template, where nothing loads or runs, and everything else is taken out there.
function cleanBrief(html) {
  const template = document.createElement("template");
  template.innerHTML = html;
  for (const node of [...template.content.querySelectorAll("*")]) {
    const allowed = Object.hasOwn(BRIEF_TAGS, node.tagName) ? BRIEF_TAGS[node.tagName] : null;
    if (!allowed) {
      node.remove(); // with all inside it: a sheet never has such a tag
      continue;
    }
    for (const name of node.getAttributeNames()) {
      const fits = BRIEF_VALUES[name];
      if (allowed.includes(name) && (!fits || fits(node.getAttribute(name)))) continue;
      if (name === "href" && allowed.includes(name)) node.setAttribute("href", "#");
      else node.removeAttribute(name);
    }
  }
  // A "· Copy link" button after the posting's link, in a sheet saved before it was taken
  // out: the link itself is enough.
  for (const button of template.content.querySelectorAll("li > a + button.copy")) {
    const gap = button.previousSibling;
    if (gap?.nodeType === Node.TEXT_NODE && gap.textContent.trim() === "·") gap.remove();
    button.remove();
  }
  return template.content;
}

// Settings → Open sources in a new tab: a sheet's outside links open in a new tab, or in
// this one. Applied to each sheet shown, and to an open one when the setting changes.
function applySourceLinks(within) {
  const newTab = setting("source_links") !== "same_tab";
  for (const anchor of within.querySelectorAll('.brief a[href^="http"], #tip a[href^="http"]')) {
    if (newTab) anchor.target = "_blank";
    else anchor.removeAttribute("target");
  }
}

// A link that opens in a new tab; only https addresses become links (saved cards come
// back from storage, so their addresses are checked here too).
function externalLink(url, text) {
  if (!/^https:\/\//i.test(url || "")) return element("span", "", text);
  const anchor = element("a", "", text);
  anchor.href = url;
  if (setting("source_links") !== "same_tab") anchor.target = "_blank";
  anchor.rel = "noopener noreferrer";
  return anchor;
}
