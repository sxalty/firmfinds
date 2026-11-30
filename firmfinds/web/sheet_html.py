"""A brief and a prep sheet as HTML for the page. The brief's text comes from web pages
and the AI, so it is untrusted: brief_html writes the HTML, and only_safe_html, the last
step, lets through only the tags, attributes and classes a brief is made of."""

import contextlib
import html
import re
from collections.abc import Callable
from html.parser import HTMLParser
from typing import Any

import markdown

from firmfinds.prep.pack import (
    Pack,
    job_footnote,
    job_rows,
    pack_parts,
)
from firmfinds.research.checks import contact_detail_in
from firmfinds.research.evidence import supporting_quote
from firmfinds.research.leaders import OUTDATED
from firmfinds.research.render import (
    ANALYSIS_LABEL,
    SOURCES_TITLE,
    TAG_LABELS,
    UNCONFIRMED_MARK,
)

# ----- Brief to HTML (the brief's text comes from web pages, so it is untrusted) -----

URL = re.compile(r"https://[^\s<>\"')\]]+")
CITATION = re.compile(r"\[(\d+)\]")
SOURCE_LINE = re.compile(r"^\[(\d+)\] (.*?) — (https://\S+)(.*?)\s*$")
BLOCK = re.compile(r"<(li|p)>(.*?)</\1>", re.DOTALL)
TAG = re.compile(r"<[^>]+>")

# What each label in the brief means, shown on hover.
TAG_TIPS = {
    TAG_LABELS["reported"]: "Officially reported by the company, e.g. in an earnings release "
    "or filing.",
    TAG_LABELS["estimate"]: "A third-party estimate, not a figure the company reported.",
    TAG_LABELS["unavailable"]: "We looked for this but didn't find it in the sources we read. "
    "It may still exist elsewhere.",
    TAG_LABELS["conflicting"]: "The sources disagree. Compare the cited sources before relying "
    "on it.",
    TAG_LABELS["outdated"]: "This information is more than 12 months old.",
}
# The color of each label, by what it means: green confirmed, blue information, amber caution,
# red a problem, gray neutral, purple the AI's own view. Every label also says it in words, so
# color is never the only signal (WCAG 1.4.1; 2026-11-09).
TAG_TONES = {
    TAG_LABELS["reported"]: "tone-confirmed",
    TAG_LABELS["estimate"]: "tone-info",
    TAG_LABELS["unavailable"]: "tone-neutral",
    TAG_LABELS["conflicting"]: "tone-problem",
    TAG_LABELS["outdated"]: "tone-caution",
}
# Skips whole tags first, so a note quoted inside a hover's attribute is left alone.
# "date not stated; " is in briefs saved before it was dropped.
TAG_OR_OUTDATED_NOTE = re.compile(rf"<[^>]+>|\((?:date not stated; )?{OUTDATED}\)")
UNCONFIRMED_TIP = (
    "The fact-checker found the main point in the cited source, but not every detail (such "
    "as a date or figure). Check the source."
)


def link(url: str, text: str | None = None) -> str:
    url = url.rstrip(".,;:")
    return f'<a href="{url}" target="_blank" rel="noopener noreferrer">{text or url}</a>'


def outside_links(fragment: str, change: Callable[[str], str]) -> str:
    """`fragment` with `change` applied to its text; tags and the text of existing links
    are left alone, so a new link is never written inside an attribute or another link."""
    parts = re.split(r"(<[^>]+>)", fragment)
    in_link = False
    for index, part in enumerate(parts):
        if part.startswith("<"):
            in_link = bool(re.match(r"<a\b", part)) or (in_link and part != "</a>")
        elif part and not in_link:
            parts[index] = change(part)
    return "".join(parts)


def link_addresses(fragment: str) -> str:
    """Bare https:// addresses in the text become links. Regression (pentest, 2026-10-31):
    linking the whole HTML also rewrote addresses inside a Markdown link's href and title,
    so the inner link's quote ended the attribute and the rest of the address became an
    event handler."""
    return outside_links(fragment, lambda text: URL.sub(lambda m: link(m.group(0)), text))


# ----- The last step: only what a brief is made of reaches the page -----

ANY_TEXT = re.compile(r".*", re.DOTALL)
CLASS_NAMES = re.compile(r"[a-z -]+")
SAFE_CLASSES = {
    "citation",
    "copy",
    "partly-mark",
    "source-details",
    "source-number",
    "sources",
    "tag",
    "tone-ai",  # the "What this means (analysis)" label
    *TAG_TONES.values(),
}
# Every tag brief_html writes, with the attributes it writes on that tag and what each may
# hold. A new tag, attribute, or class in a brief must be added here, or it is left out.
SAFE_TAGS: dict[str, dict[str, re.Pattern[str]]] = {
    "a": {
        "href": ANY_TEXT,  # written out only as https, else as "#"
        "target": re.compile("_blank"),
        "rel": re.compile("noopener noreferrer"),
        "class": CLASS_NAMES,
        "title": ANY_TEXT,
        "data-source": re.compile(r"\d+"),
        "data-quote": ANY_TEXT,
    },
    "button": {
        "type": re.compile("button"),
        "class": CLASS_NAMES,
        "data-copy": ANY_TEXT,
        "data-tip": ANY_TEXT,
    },
    "span": {"class": CLASS_NAMES, "tabindex": re.compile("0"), "data-tip": ANY_TEXT},
    "strong": {"class": CLASS_NAMES, "tabindex": re.compile("0"), "data-tip": ANY_TEXT},
    "li": {"id": re.compile(r"src-\d+")},
    "ol": {"class": CLASS_NAMES},
    **dict.fromkeys(("blockquote", "br", "code", "em", "h1", "h2", "h3", "h4", "h5", "h6"), {}),
    **dict.fromkeys(("hr", "p", "pre", "ul"), {}),
}
VOID_TAGS = {"br", "hr"}  # tags with no closing tag


class SafeHtml(HTMLParser):
    """Reads HTML and writes it out again from its parts, keeping only what a brief is made
    of: brief_html's own tags, their attributes with the kind of value it gives them, and
    text. Whatever else the HTML holds came from a web page or the AI and is left out."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rebuilt: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in SAFE_TAGS:
            self.rebuilt.append(f"<{tag}{self.attributes(tag, attrs)}>")

    def attributes(self, tag: str, attrs: list[tuple[str, str | None]]) -> str:
        """The tag's attributes, written out again. Only an attribute's first value counts,
        as in a browser, and an address that isn't https becomes "#"."""
        seen: set[str] = set()
        written = ""
        for name, found in attrs:
            value = found or ""
            allowed = SAFE_TAGS[tag].get(name)
            first = name not in seen
            seen.add(name)
            if not first or not allowed or not allowed.fullmatch(value):
                continue
            if name == "class" and not set(value.split()) <= SAFE_CLASSES:
                continue
            if name == "href" and not value.startswith("https://"):
                value = "#"
            written += f' {name}="{html.escape(value)}"'
        return written

    def handle_endtag(self, tag: str) -> None:
        if tag in SAFE_TAGS and tag not in VOID_TAGS:
            self.rebuilt.append(f"</{tag}>")

    def handle_data(self, data: str) -> None:
        self.rebuilt.append(html.escape(data, quote=False))


def only_safe_html(fragment: str) -> str:
    """The HTML rebuilt from its tags, attributes, and text, keeping only what a brief is
    made of (SAFE_TAGS) and only https links. The page puts a brief's HTML in as it is, so
    this is what stands between a web page's text and the reader's browser, whatever a
    step before it got wrong.

    Regression (security cycle, 2026-11-15): the last step used to be two replacements over
    the whole HTML, and one rewrote href="…" wherever it found it. A hover quote or a
    link's title ending in "href=" made it read on from that attribute's closing quotation
    mark to the next one in the text, and the words after it became attributes of the
    link: onmouseover reached the browser, where only the script policy stopped it. It was
    the third bug of this kind (2026-10-31, 2026-11-09), so nothing is patched in place
    any more: the HTML is read, and only what is allowed is written out again."""
    parser = SafeHtml()
    parser.feed(fragment)
    parser.close()
    return "".join(parser.rebuilt)


def parse_sources(sources_text: str) -> dict[str, dict[str, str]]:
    """The '[n] Title — url · details' lines at the end of a brief."""
    sources = {}
    for line in sources_text.splitlines():
        if match := SOURCE_LINE.match(line.strip()):
            number, title, url, details = match.groups()
            sources[number] = {
                "title": title,
                "url": url,
                "site": url.split("/")[2].removeprefix("www."),
                "details": details.strip(" ·"),
            }
    return sources


def brief_html(
    markdown_text: str,
    contents: dict[str, str] | None = None,
    quote_of: Callable[[str, str], str | None] | None = None,
) -> dict[str, Any]:
    """The brief as safe HTML, plus each source's preview data for hovering.

    Each citation links straight to its source and carries the sentence from that source
    that best supports the claim it follows, unless that sentence holds an email address or
    phone number: prep sheets show no contact details (research/checks.py), and a web page
    can plant them for the AI to repeat. `contents` maps source URLs to their text:
    URLs, because the numbers in the brief are display numbers, not internal source ids.
    `quote_of` (a line's words, a source's URL) gives the quote instead, for a prep pack,
    whose lines were quoted when their brief was written.
    """
    contents = contents or {}
    body, _, sources_text = markdown_text.partition(f"\n## {SOURCES_TITLE}\n")
    sources = parse_sources(sources_text)

    def citation(number: str, claim: str) -> str:
        if number not in sources:
            return f"[{number}]"
        url = sources[number]["url"]
        quote = quote_of(claim, url) if quote_of else supporting_quote(claim, contents.get(url, ""))
        if quote and contact_detail_in(quote):
            quote = None  # a page can plant an email or phone number (2026-11-30)
        quote_attribute = f' data-quote="{html.escape(quote, quote=True)}"' if quote else ""
        return (
            f'<a class="citation" href="{html.escape(sources[number]["url"], quote=True)}" '
            f'target="_blank" rel="noopener noreferrer" data-source="{number}"'
            f"{quote_attribute}>[{number}]</a>"
        )

    def cite_block(match: re.Match) -> str:
        """Source numbers in a line's text become citation links. Regression (security
        cycle, 2026-11-09): a number inside a link's address or title became one too, and
        its quotes ended that attribute early."""
        claim = html.unescape(TAG.sub("", match.group(2)))
        inner = outside_links(
            match.group(2),
            lambda text: CITATION.sub(lambda m: citation(m.group(1), claim), text),
        )
        return f"<{match.group(1)}>{inner}</{match.group(1)}>"

    body_html = markdown.markdown(html.escape(body, quote=False))
    body_html = link_addresses(body_html)
    body_html = BLOCK.sub(cite_block, body_html)
    for label, tip in TAG_TIPS.items():
        body_html = body_html.replace(
            f"<strong>{label}:</strong>",
            f'<strong class="tag {TAG_TONES[label]}" tabindex="0" '
            f'data-tip="{html.escape(tip, quote=True)}">{label}</strong>:',
        )
    body_html = body_html.replace(
        f"<strong>{ANALYSIS_LABEL}:</strong>",
        f'<strong class="tag tone-ai">{ANALYSIS_LABEL}</strong>:',
    )
    body_html = TAG_OR_OUTDATED_NOTE.sub(
        lambda found: (
            found[0]
            if found[0].startswith("<")
            else f'<span class="tag tone-caution">{found[0]}</span>'
        ),
        body_html,
    )
    body_html = body_html.replace(
        f"<strong>{UNCONFIRMED_MARK}</strong>",
        f'<span class="tag tone-caution partly-mark" tabindex="0" '
        f'data-tip="{html.escape(UNCONFIRMED_TIP, quote=True)}">{UNCONFIRMED_MARK}</span>',
    )
    items = "".join(
        f'<li id="src-{number}"><span class="source-number">[{number}]</span> '
        f"{link(html.escape(source['url'], quote=True), html.escape(source['title']))} "
        f'<span class="source-details">{html.escape(source["details"])}</span></li>'
        for number, source in sources.items()
    )
    sources_html = f'<h2>{SOURCES_TITLE}</h2><ol class="sources">{items}</ol>' if items else ""
    return {"html": only_safe_html(body_html + sources_html), "sources": sources}


# ----- A prep pack as HTML (prep/pack.py) -----


def claim_key(text: str) -> str:
    """A line's words without its source numbers or marks, to find the same line again."""
    text = CITATION.sub(" ", text).replace(UNCONFIRMED_MARK, " ").replace("*", "")
    return " ".join(text.lower().split())


class QuoteReader(HTMLParser):
    """Collects a brief's hover quotes: for each line, the quote each citation carries."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.line: list[str] | None = None
        self.cited: list[tuple[str, str]] = []  # (source number, quote) in the open line
        self.found: dict[tuple[str, str], str] = {}  # (line's words, source number) -> quote

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("li", "p"):
            self.line, self.cited = [], []
        elif tag == "a" and self.line is not None:
            given = dict(attrs)
            if given.get("data-source") and given.get("data-quote"):
                self.cited.append((given["data-source"] or "", given["data-quote"] or ""))

    def handle_endtag(self, tag: str) -> None:
        if tag in ("li", "p") and self.line is not None:
            key = claim_key("".join(self.line))
            for number, quote in self.cited:
                self.found.setdefault((key, number), quote)
            self.line = None

    def handle_data(self, data: str) -> None:
        if self.line is not None:
            self.line.append(data)


def brief_quotes(brief: dict) -> dict[tuple[str, str], str]:
    """{(a line's words, a source's URL): the quote shown under that citation} for a
    brief as sent to the page or saved."""
    reader = QuoteReader()
    with contextlib.suppress(Exception):  # a damaged saved brief just has no quotes
        reader.feed(str(brief.get("html") or ""))
        reader.close()
    sources = brief.get("sources") or {}
    return {
        (key, sources[number]["url"]): quote
        for (key, number), quote in reader.found.items()
        if isinstance(sources.get(number), dict) and sources[number].get("url")
    }


def copy_button(value: str, label: str | None = None) -> str:
    shown = html.escape(label or value)
    return (
        f'<button type="button" class="copy" data-copy="{html.escape(value, quote=True)}" '
        f'data-tip="Click to copy">{shown}</button>'
    )


def job_html(pack: Pack) -> str:
    """The fields the posting states. Company, role, pay, deadline and link copy on click
    (2026-11-16); the ones it doesn't state are named once underneath (on
    2026-11-17)."""
    items = []
    for label, value, copies in job_rows(pack.posting):
        if label == "Link" and copies:
            shown = f"{link(html.escape(value, quote=True), 'Open the posting')} · "
            shown += copy_button(value, "Copy link")
        else:
            shown = copy_button(value) if copies else html.escape(value)
        items.append(f"<li><strong>{label}:</strong> {shown}</li>")
    footnote = html.escape(job_footnote(pack.posting))
    return f"<h2>The job</h2><ul>{''.join(items)}</ul><p><em>{footnote}</em></p>"


def pack_html(pack: Pack, brief: dict) -> dict[str, Any]:
    """The pack for the page: its HTML, its numbered sources, and the whole pack as text.
    The cited sections are rendered like a brief; a line keeps the hover quotes its brief
    gave it, and a talking point shows the quotes of the facts it rests on."""
    parts = pack_parts(pack)
    quotes = brief_quotes(brief) | {
        (claim_key(text), url): quote for (text, url), quote in pack.page_quotes.items()
    }
    talk = pack.talk
    rests_on = {
        claim_key(line.text): [claim_key(fact.text) for fact in line.rests_on]
        for line in (
            *talk.talking_points,
            *talk.likely_questions,
            *talk.recruiter_questions,
            *talk.manager_questions,
        )
    }

    def quote_of(claim: str, url: str) -> str | None:
        key = claim_key(claim)
        for words in (key, *rests_on.get(key, [])):
            if quote := quotes.get((words, url)):
                return quote
        return None

    cited = "\n".join(parts[name] for name in ("head", "cited", "notes", "sources"))
    page = brief_html(cited, quote_of=quote_of)
    body = page["html"].replace("<h2>", job_html(pack) + "<h2>", 1)
    return {"html": only_safe_html(body), "sources": page["sources"], "markdown": parts["markdown"]}
