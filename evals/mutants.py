"""Plant fake bugs one at a time and check the tests catch each one (mutation testing).

    uv run python -m evals.mutants

Each fake bug is a small, realistic mistake in code that protects trust or credits. The
file is changed, the whole test suite runs, and the file is restored, whatever happens.
A fake bug the tests miss ("survived") means a missing test. No API calls.
"""

import signal
import subprocess
import sys
from pathlib import Path

# (file, original text, buggy text, what the bug would do to a user)
FAKE_BUGS = [
    (
        "company_brief/checks.py",
        "            return True  # news reports an event within days",
        "            pass",
        "dates a few days before an article are left out",
    ),
    (
        "company_brief/checks.py",
        "published Dec 15)\n    return False",
        "published Dec 15)\n    return True",
        "a made-up year passes the year check",
    ),
    (
        "company_brief/checks.py",
        'bullet.text = TYPED_CITATION.sub("", bullet.text).strip()',
        "bullet.text = bullet.text.strip()",
        "a typed [10] stays in the text and true figures are removed",
    ),
    (
        "company_brief/checks.py",
        "part in OTHER_TEAMS for part in re.split",
        "part in () for part in re.split",
        "hr-support@ is shown as a contact",
    ),
    (
        "company_brief/checks.py",
        "        if real:\n",
        "        if titles:\n",
        "people without a title are shown",
    ),
    (
        "company_brief/checks.py",
        "in VAGUE_TITLES:\n            title = NO_TITLE",
        "in ():\n            title = NO_TITLE",
        "'leadership' is shown as a title",
    ),
    (
        "company_brief/checks.py",
        "unsupported := numbers_in(bullet.text) - fact_numbers",
        "unsupported := set()",
        "an invented financial figure is kept",
    ),
    (
        "company_brief/checks.py",
        "    if email := EMAIL_PATTERN.search(text):\n        return email.group()",
        "    if email := None:\n        return email.group()",
        "an email the writer typed is shown",
    ),
    (
        "company_brief/checks.py",
        "if not (is_official(source.url, official_domain) and is_contact_page(source.url)):",
        "if not is_official(source.url, official_domain):",
        "resellers' phone numbers from directory pages are shown",
    ),
    (
        "company_brief/checks.py",
        'return region if region in phonenumbers.SUPPORTED_REGIONS else "US"',
        'return "US"',
        "local numbers from .vn or .co.uk sites are dropped",
    ),
    (
        "company_brief/checks.py",
        '        return "partnerships"\n    if "sales" in words:',
        '        return channel\n    if "sales" in words:',
        "a partner line is filed under Main contact",
    ),
    (
        "company_brief/checks.py",
        "    if len(days) != 1:\n        return text",
        "    if not days:\n        return text",
        "05/06/2026 is silently guessed as one of two dates",
    ),
    (
        "company_brief/checks.py",
        "            if is_other_team(value) or any(",
        "            if False or any(",
        "press@ is shown as a sales contact",
    ),
    (
        "company_brief/checks.py",
        "and near_name(email, surname, cited)",
        "and True",
        "someone else's email is attributed to a person",
    ),
    (
        "company_brief/fact_check.py",
        'REMOVE = ("not_supported", "contradicted")',
        'REMOVE = ("contradicted",)',
        "unsupported claims stay in the brief",
    ),
    (
        "company_brief/fact_check.py",
        '            bullet.tag = "unconfirmed"',
        "            pass",
        "partly supported claims aren't labeled",
    ),
    (
        "company_brief/fact_check.py",
        "SUMMARY_PASSAGES = 5",
        "SUMMARY_PASSAGES = 3",
        "true TL;DR summaries are removed for lack of evidence",
    ),
    (
        "company_brief/evidence.py",
        "sum(1 / frequency[word] for word in shared)",
        "len(shared)",
        "a CEO claim is checked against other people's bios",
    ),
    (
        "company_brief/pages.py",
        "if len(line.split()) < MIN_WORDS_PER_LINE or line not in seen:",
        "if True:",
        "repeated paragraphs use up the reading limit",
    ),
    (
        "company_brief/pages.py",
        "    return short and is_name_heading(previous)",
        "    return False",
        "every leader's title is hidden",
    ),
    (
        "company_brief/pages.py",
        "    if DATE.search(line):\n        return True  # a publication or event date",
        "    if False:\n        return True  # a publication or event date",
        "press-release dates are dropped",
    ),
    (
        "company_brief/pages.py",
        "        if position > limit and is_contact_line(line):",
        "        if False:",
        "a partner email at the end of a long page is lost",
    ),
    (
        "company_brief/services.py",
        "            if self.pool_credits.get(pool, 0) >= credits:",
        "            if True:",
        "agents spend more search credits than their pool",
    ),
    (
        "company_brief/services.py",
        "            self.budget.settle_credits(estimated_credits, 0)\n            raise",
        "            raise",
        "a failed search still counts as spent credits",
    ),
    (
        "company_brief/services.py",
        "time.time() - cache_file.stat().st_mtime < self.cache_seconds",
        "True",
        "an expired cache is used forever (stale briefs)",
    ),
    (
        "company_brief/research.py",
        'status == "name_not_on_page":',
        'status == "never":',
        "another company's website is researched",
    ),
    (
        "company_brief/lookup.py",
        "if not same_name(company, name)]",
        "if True]",
        "a correct name is offered as a 'Did you mean' correction",
    ),
    (
        "company_brief/web.py",
        'm.group(0) if m.group(1).startswith("https://") else',
        "m.group(0) if True else",
        "a javascript: link in a brief survives",
    ),
    (
        "company_brief/discovery.py",
        "            return numbers[0], NO_LIMIT",
        "            return numbers[0], numbers[0]",
        "'500+' is read as exactly 500",
    ),
    (
        "company_brief/render.py",
        "return self.numbers.setdefault(source_id, len(self.numbers) + 1)",
        "return self.numbers.setdefault(source_id, source_id)",
        "source numbers look random again",
    ),
]


# Round 2: limits, ranking, the web page, and the agents (2026-10-16).
FAKE_BUGS += [
    (
        "company_brief/checks.py",
        "                named = country_named_in(context)\n",
        "                named = None\n",
        "a UAE number labeled 'United Arab Emirates' is read as American",
    ),
    (
        "company_brief/checks.py",
        "                if unsure and foreign_codes:\n                    continue",
        "                if False:\n                    continue",
        "a bare number on a .com site is guessed to be American",
    ),
    (
        "company_brief/services.py",
        "            if self.llm_calls >= self.max_llm_calls:",
        "            if False:",
        "a brief makes unlimited Gemini calls",
    ),
    (
        "company_brief/services.py",
        "            if self.credits_used + credits > self.max_credits:",
        "            if False:",
        "a brief spends more than its Tavily credit cap",
    ),
    (
        "company_brief/services.py",
        "        if len(self._calls) < self.max_calls:\n            return 0",
        "        if True:\n            return 0",
        "the per-minute Gemini limit never waits",
    ),
    (
        "company_brief/web.py",
        "    if not lock.acquire(blocking=False):",
        "    if False:",
        "two searches run at once and spend credits twice",
    ),
    (
        "company_brief/web.py",
        "        if number not in sources:",
        "        if False:",
        "a citation to a missing source breaks the page",
    ),
    (
        "company_brief/research.py",
        "bonus = OFFICIAL_BONUS if is_official(result.url, official_domain) else 0",
        "bonus = 0",
        "the company's own pages lose their ranking boost",
    ),
    (
        "company_brief/research.py",
        '[e for e in ranked if group in e["groups"]][:MIN_SOURCES_PER_GROUP]',
        '[e for e in ranked if group in e["groups"]][:0]',
        "a section can get no sources at all",
    ),
    (
        "company_brief/research.py",
        "MAX_WEB_SOURCES = 10\n",
        "MAX_WEB_SOURCES = 11\n",
        "more than 10 pages are read (more credits)",
    ),
    (
        "company_brief/research.py",
        "        findings.facts = [fact for fact in findings.facts if fact.source_ids]",
        "        pass",
        "facts citing sources the analyst never had are kept",
    ),
    (
        "company_brief/research.py",
        "    if writer_failed or not any(f.facts for f in findings):",
        "    if writer_failed:",
        "an empty brief full of 'not found' is shown instead of a plain message",
    ),
    (
        "company_brief/react.py",
        "forced = tool_calls_used >= max_tool_calls or ",
        "forced = ",
        "an agent goes over its tool-call limit",
    ),
    (
        "company_brief/react.py",
        'str(v).strip().lower() for k, v in args.items() if k != "reason"}',
        "str(v).strip().lower() for k, v in args.items()}",
        "an agent repeats the same search with new wording",
    ),
    (
        "company_brief/discovery.py",
        '    if found.in_area == "yes":\n        return "in_area"',
        '    if found.in_area == "no":\n        return "in_area"',
        "companies elsewhere are listed as local",
    ),
    (
        "company_brief/discovery.py",
        "        AREA_RANK[candidate.area],\n",
        "",
        "local companies no longer come first",
    ),
    (
        "company_brief/discovery.py",
        "return 2 * EARTH_RADIUS_MILES * math.asin",
        "return EARTH_RADIUS_MILES * math.asin",
        "distances are half what they should be",
    ),
    (
        "company_brief/render.py",
        "return published is not None and now - published > STALE_AFTER",
        "return False",
        "sources over a year old aren't flagged",
    ),
    (
        "company_brief/pages.py",
        '    if url.startswith("mailto:"):',
        "    if False:",
        "emails in mailto links are lost",
    ),
    (
        "company_brief/pages.py",
        '        return f"{text}{EXTERNAL_LINK_MARK}({url})"',
        "        return text",
        "discovery loses links to company websites",
    ),
    (
        "company_brief/checks.py",
        "merged.setdefault(name.lower(), (name, [], set()))",
        "merged.setdefault(name, (name, [], set()))",
        "'JANE DOE' and 'Jane Doe' are listed twice",
    ),
    (
        "company_brief/websites.py",
        "or brand in final)",
        ")",
        "deskera.com -> deskera.co.uk is called an acquisition",
    ),
    (
        "company_brief/websites.py",
        "blocked = error.code in (401, 403, 429)",
        "blocked = False",
        "a site that blocks checks is called unreachable",
    ),
    (
        "company_brief/tools.py",
        "for match in found[:MAX_MATCHES_PER_SOURCE]:",
        "for match in found:",
        "one source's matches hide the others from the reviewer",
    ),
    (
        "company_brief/evidence.py",
        "if len(claim_words & words(sentence)) > 1 and score > best_score:",
        "if score > best_score:",
        "a hover quote can be a sentence sharing one word",
    ),
]


# A fake bug can make a test wait forever (with the one-run lock off, a test waited for a
# second run): a hang counts as caught. Restoring the file must survive being stopped too.
TEST_TIMEOUT_SECONDS = 120


def run_tests() -> bool:
    """True if the test suite passes (so the fake bug went unnoticed)."""
    try:
        result = subprocess.run(
            [sys.executable, "-m", "pytest", "-x", "-q", "-p", "no:cacheprovider"],
            capture_output=True,
            text=True,
            timeout=TEST_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired:
        return False
    return result.returncode == 0


def restore_on_stop(path: Path, text: str) -> None:
    """If this run is stopped (Ctrl+C or a time limit), put the real code back first."""

    def handler(signum, frame):
        path.write_text(text)
        raise SystemExit(f"Stopped; {path} restored.")

    signal.signal(signal.SIGTERM, handler)
    signal.signal(signal.SIGINT, handler)


def main() -> int:
    if not run_tests():
        print("The tests fail without any fake bug; fix them first.")
        return 1
    survived = []
    skipped = 0
    for number, (file, original, buggy, effect) in enumerate(FAKE_BUGS, start=1):
        path = Path(file)
        text = path.read_text()
        if text.count(original) != 1:
            print(f"{number:2}. SKIPPED (code moved): {effect}")
            skipped += 1
            continue
        restore_on_stop(path, text)
        path.write_text(text.replace(original, buggy))
        try:
            missed = run_tests()
        finally:
            path.write_text(text)
        print(f"{number:2}. {'SURVIVED' if missed else 'caught  '}  {effect}")
        if missed:
            survived.append(effect)
    tried = len(FAKE_BUGS) - skipped
    print(f"\n{tried - len(survived)}/{tried} fake bugs caught ({skipped} skipped).")
    return 1 if survived else 0


if __name__ == "__main__":
    raise SystemExit(main())
