"""Plant fake bugs one at a time and check the tests catch each one (mutation testing).

    uv run python -m evals.mutants

Each fake bug is a small, realistic mistake in code that protects trust or credits. The
file is changed, the tests run (the browser tests for the page's own files, the fast tests
for the rest), and the file is restored, whatever happens.
A fake bug the tests miss ("survived") means a missing test. No API calls.
"""

import signal
import subprocess
import sys
from pathlib import Path

# (file, original text, buggy text, what the bug would do to a user)
FAKE_BUGS = [
    (
        "firmfinds/research/checks.py",
        "            return True  # news reports an event within days",
        "            pass",
        "dates a few days before an article are left out",
    ),
    (
        "firmfinds/research/checks.py",
        "published Dec 15)\n    return False",
        "published Dec 15)\n    return True",
        "a made-up year passes the year check",
    ),
    (
        "firmfinds/research/checks.py",
        'bullet.text = TYPED_CITATION.sub("", bullet.text).strip()',
        "bullet.text = bullet.text.strip()",
        "a typed [10] stays in the text and true figures are removed",
    ),
    (
        "firmfinds/research/checks.py",
        "        if real:\n",
        "        if titles:\n",
        "people without a title are shown",
    ),
    (
        "firmfinds/research/checks.py",
        "in VAGUE_TITLES:\n            title = NO_TITLE",
        "in ():\n            title = NO_TITLE",
        "'leadership' is shown as a title",
    ),
    (
        "firmfinds/research/checks.py",
        "if unsupported := unsupported_numbers(bullet.text, known):",
        "if unsupported := set():",
        "an invented financial figure is kept",
    ),
    (
        "firmfinds/research/checks.py",
        "    if email := EMAIL_PATTERN.search(text):\n        return email.group()",
        "    if email := None:\n        return email.group()",
        "an email the writer typed is shown",
    ),
    (
        "firmfinds/research/checks.py",
        "    if len(days) != 1:\n        return text",
        "    if not days:\n        return text",
        "05/06/2026 is silently guessed as one of two dates",
    ),
    (
        "firmfinds/research/fact_check.py",
        'REMOVE = ("not_supported", "contradicted")',
        'REMOVE = ("contradicted",)',
        "unsupported claims stay in the brief",
    ),
    (
        "firmfinds/research/fact_check.py",
        'elif check.verdict == "partly":\n            bullet.tag = "unconfirmed"',
        'elif check.verdict == "partly":\n            pass',
        "partly supported claims aren't labeled",
    ),
    (
        "firmfinds/research/fact_check.py",
        "SUMMARY_PASSAGES = 5",
        "SUMMARY_PASSAGES = 3",
        "true TL;DR summaries are removed for lack of evidence",
    ),
    (
        "firmfinds/core/chunks.py",
        "rarity = math.log(1 + ",
        "rarity = 1 + 0 * math.log(1 + ",
        "a CEO claim is checked against other people's bios",
    ),
    (
        "firmfinds/core/pages.py",
        "repeated_paragraph = len(line.split()) >= MIN_WORDS_PER_LINE and line in seen",
        "repeated_paragraph = False",
        "repeated paragraphs use up the reading limit",
    ),
    (
        "firmfinds/core/pages.py",
        "    return short and is_name_heading(previous)",
        "    return False",
        "every leader's title is hidden",
    ),
    (
        "firmfinds/core/pages.py",
        "    if DATE.search(line):\n        return True  # a publication or event date",
        "    if False:\n        return True  # a publication or event date",
        "press-release dates are dropped",
    ),
    (
        "firmfinds/ai/lumen.py",
        "    *MODEL_DOWN,",
        "",
        "a Lumen model that is down stops the brief instead of the next model answering",
    ),
    (
        "firmfinds/ai/react.py",
        "        good = [item for item in items if is_valid(item_type, item)]",
        "        good = []",
        "one malformed fact throws away an analyst's good facts",
    ),
    (
        "firmfinds/core/chunks.py",
        "        if i not in chosen and cost <= budget:",
        "        if False:",
        "a long page's best parts past its opening are never read",
    ),
    (
        "firmfinds/research/graph.py",
        '            if text := readable_text(texts.get(source.url, ""), MAX_PAGE_CHARS):',
        '            if text := readable_text(texts.get(source.url, ""), MAX_SOURCE_CHARS):',
        "long pages are cut at 6,000 characters again",
    ),
    (
        "firmfinds/core/chunks.py",
        "            found += TITLES[word].split()",
        "            pass",
        "a claim about the CFO misses 'Chief Financial Officer' in its source",
    ),
    (
        "firmfinds/core/chunks.py",
        "    found += figures(text)",
        "    pass",
        "'$401.3 million' misses '401,305' in a financial table",
    ),
    (
        "firmfinds/core/budget.py",
        "            if self.pool_credits.get(pool, 0) >= credits:",
        "            if True:",
        "agents spend more search credits than their pool",
    ),
    (
        "firmfinds/core/search.py",
        "            self.budget.settle_credits(estimated_credits, 0)\n            raise",
        "            raise",
        "a failed search still counts as spent credits",
    ),
    (
        "firmfinds/core/search.py",
        "self.shared.get(cache_key, self.cache_seconds)",
        'self.shared.get(cache_key, float("inf"))',
        "an expired cache is used forever (stale briefs)",
    ),
    (
        "firmfinds/research/graph.py",
        'status == "name_not_on_page":',
        'status == "never":',
        "another company's website is researched",
    ),
    (
        "firmfinds/discovery/lookup.py",
        "if not same_name(company, name)]",
        "if True]",
        "a correct name is offered as a 'Did you mean' correction",
    ),
    (
        "firmfinds/web/sheet_html.py",
        'if name == "href" and not value.startswith("https://"):',
        'if name == "href" and False:',
        "a javascript: link in a brief survives",
    ),
    (
        "firmfinds/web/sheet_html.py",
        "if not first or not allowed or not allowed.fullmatch(value):",
        "if not first:",
        "an attribute a brief never writes (onmouseover, style) reaches the page",
    ),
    (
        "firmfinds/web/sheet_html.py",
        'if name == "class" and not set(value.split()) <= SAFE_CLASSES:',
        'if name == "class" and False:',
        "a brief's text can take the look of another part of the page",
    ),
    (
        "firmfinds/research/render.py",
        "return self.numbers.setdefault(source_id, len(self.numbers) + 1)",
        "return self.numbers.setdefault(source_id, source_id)",
        "source numbers look random again",
    ),
]


# Round 2: limits, ranking, the web page, and the agents (2026-10-16).
FAKE_BUGS += [
    (
        "firmfinds/core/budget.py",
        "            if self.llm_calls >= self.max_llm_calls:",
        "            if False:",
        "a brief makes unlimited AI calls",
    ),
    (
        "firmfinds/core/budget.py",
        "            if self.credits_used + credits > self.max_credits:",
        "            if False:",
        "a brief spends more than its Tavily credit cap",
    ),
    (
        "firmfinds/web/runs.py",
        "            if key in self.running:\n                return BUSY",
        "            if False:\n                return BUSY",
        "one person's two searches run at once and spend credits twice",
    ),
    (
        "firmfinds/web/runs.py",
        "            if len(self.running) >= self.size:",
        "            if False:",
        "more searches run at once than the server allows",
    ),
    (
        "firmfinds/web/sheet_html.py",
        "        if number not in sources:",
        "        if False:",
        "a citation to a missing source breaks the page",
    ),
    (
        "firmfinds/research/graph.py",
        "OFFICIAL_BONUS if filing or is_official(result.url, official_domain) else 0",
        "0",
        "the company's own pages lose their ranking boost",
    ),
    (
        "firmfinds/research/graph.py",
        '[e for e in ranked if group in e["groups"]][:MIN_SOURCES_PER_GROUP]',
        '[e for e in ranked if group in e["groups"]][:0]',
        "a section can get no sources at all",
    ),
    (
        "firmfinds/research/graph.py",
        "MAX_WEB_SOURCES = 11\n",
        "MAX_WEB_SOURCES = 12\n",
        "more than 11 pages are read (more credits)",
    ),
    (
        "firmfinds/research/graph.py",
        "        findings.facts = [fact for fact in findings.facts if fact.source_ids]",
        "        pass",
        "facts citing sources the analyst never had are kept",
    ),
    (
        "firmfinds/research/graph.py",
        "    if writer_failed or not any(f.facts for f in findings):",
        "    if writer_failed:",
        "an empty brief full of 'not found' is shown instead of a plain message",
    ),
    (
        "firmfinds/ai/react.py",
        "forced = tool_calls_used >= max_tool_calls or ",
        "forced = ",
        "an agent goes over its tool-call limit",
    ),
    (
        "firmfinds/ai/react.py",
        'str(v).strip().lower() for k, v in args.items() if k != "reason"}',
        "str(v).strip().lower() for k, v in args.items()}",
        "an agent repeats the same search with new wording",
    ),
    (
        "firmfinds/research/render.py",
        "return published is not None and now - published > STALE_AFTER",
        "return False",
        "sources over a year old aren't flagged",
    ),
    (
        "firmfinds/research/checks.py",
        "merged.setdefault(name.lower(), (name, [], set()))",
        "merged.setdefault(name, (name, [], set()))",
        "'JANE DOE' and 'Jane Doe' are listed twice",
    ),
    (
        "firmfinds/discovery/websites.py",
        "or brand in final)",
        ")",
        "deskera.com -> deskera.co.uk is called an acquisition",
    ),
    (
        "firmfinds/discovery/websites.py",
        "blocked = error.code in (400, 401, 403, 429)",
        "blocked = False",
        "a site that blocks checks is called unreachable",
    ),
    (
        "firmfinds/research/evidence.py",
        "if len(claim_words & meaningful(sentence)) > 1 and score > best_score:",
        "if score > best_score:",
        "a hover quote can be a sentence sharing one word",
    ),
    (
        "firmfinds/research/checks.py",
        "        unsupported_numbers(brief.financial_summary, shown)\n",
        "        set()\n",
        "the 'What this means' line can cite a figure the brief doesn't show",
    ),
    (
        "firmfinds/research/checks.py",
        "    if len(figures) < 2:\n        return cleaned, None",
        "    if False:\n        return cleaned, None",
        "a 'What this means' line is written from a single figure",
    ),
    (
        "firmfinds/research/checks.py",
        "        if pattern.search(reported) and not pattern.search(shown)",
        "        if pattern.search(reported) and not pattern.search(reported)",
        "free cash flow left out of a brief goes unnoticed in the run log",
    ),
    (
        "firmfinds/research/render.py",
        "        if label.lower() not in labels",
        "        if False",
        "a skipped profitability figure gets no 'not found' line",
    ),
]


# Round 3: privacy, limits, failures and the trust rules the first two rounds missed, each one
# undetected by the tests before the test-suite round of 2026-11-06.
FAKE_BUGS += [
    (
        "firmfinds/accounts/briefs.py",
        '"SELECT brief, saved_at FROM saved_briefs WHERE user_id = %s"',
        '"SELECT brief, saved_at FROM saved_briefs WHERE %s IS NOT NULL"',
        "a prep sheet is built from another account's saved research",
    ),
    (
        "firmfinds/accounts/briefs.py",
        '"DELETE FROM saved_briefs WHERE user_id = %s RETURNING id"',
        '"DELETE FROM saved_briefs WHERE %s IS NOT NULL RETURNING id"',
        "'Delete all my briefs' deletes everyone's",
    ),
    (
        "firmfinds/accounts/settings.py",
        '        self.store.run("DELETE FROM prep_packs WHERE user_id = %s", (user_id,))\n',
        "",
        "deleting an account leaves its prep sheets in the database",
    ),
    (
        "firmfinds/accounts/settings.py",
        '        self.store.run("DELETE FROM auth.users WHERE id = %s", (user_id,))\n',
        "",
        "deleting an account leaves its sign-in working",
    ),
    (
        "firmfinds/accounts/usage.py",
        '" AND kind = ANY(%s) AND guest_hash IS NOT NULL"',
        '" AND kind = ANY(%s)"',
        "accounts' uses eat up the guests' shared pool on the live site",
    ),
    (
        "firmfinds/web/routes/account.py",
        "        server.briefs.delete_all(user_id)\n        server.packs.delete_all(user_id)\n",
        "        server.briefs.delete_all(user_id)\n",
        "deleting an account leaves its prep sheets in memory",
    ),
    (
        "firmfinds/web/routes/prep.py",
        '    if not same_website(record, start["website"]):\n',
        "    if False:\n",
        "a sheet is cut from a recent brief on another company with the same name",
    ),
    (
        "firmfinds/web/server.py",
        """    except Exception:
        return JSONResponse({"error": message}, status_code=503)""",
        """    except ZeroDivisionError:
        return JSONResponse({"error": message}, status_code=503)""",
        "the database being down on saved lists is a raw server error",
    ),
    (
        "firmfinds/research/checks.py",
        "        if not amount_backed_up(value, currency, known)\n",
        "        if value not in known\n",
        "$500 million is accepted for a fact of ¥500 million",
    ),
    (
        "firmfinds/research/checks.py",
        "|crores?|lakhs?|tỷ|triệu|tn|bn|mn|mm|t|b|m|k)",
        "|tn|bn|mn|mm|t|b|m)",
        "$500K is accepted for a fact of $500 million",
    ),
    (
        "firmfinds/research/checks.py",
        "    if section in DATED_SECTIONS and is_impossible_date(bullet.text):\n",
        "    if False:\n",
        "a date like June 31 loses the whole brief",
    ),
    (
        "firmfinds/research/checks.py",
        "    cleaned, note = check_financial_summary(cleaned)\n",
        "    note = None\n",
        "the 'What this means' line isn't checked against the figures shown",
    ),
    (
        "firmfinds/research/graph.py",
        """        brief, note = check_financial_summary(brief)
        removed += [note] if note else []
""",
        "",
        "the 'What this means' line keeps a figure the fact-checker removed",
    ),
    (
        "firmfinds/research/graph.py",
        "    if skipped := unchecked_count(claims, checks):\n",
        "    if skipped := 0:\n",
        "a reader isn't told the fact-checker skipped claims",
    ),
    (
        "firmfinds/research/fact_check.py",
        '            bullet.tag = "unconfirmed"\n        elif check.verdict in REMOVE:',
        "            continue\n        elif check.verdict in REMOVE:",
        "a claim the fact-checker skipped looks checked",
    ),
    (
        "firmfinds/research/fact_check.py",
        'PASSAGE_TAG = re.compile(r"<\\s{0,3}/?\\s{0,3}passage\\b[^<>]*>?", re.IGNORECASE)',
        'PASSAGE_TAG = re.compile(r"</?passage>")',
        "a web page can close its quote with </PASSAGE> and talk to the fact-checker",
    ),
    (
        "firmfinds/research/fact_check.py",
        """title = clean_passage(" ".join(source.title.split()))""",
        "title = source.title",
        "a web page's title can write claims of its own for the fact-checker",
    ),
    (
        "firmfinds/research/update.py",
        "    except (AttributeError, KeyError, TypeError, ValueError):\n        return False",
        "    except ZeroDivisionError:\n        return False",
        "a damaged saved record is a raw server error",
    ),
    (
        "firmfinds/research/update.py",
        "    if not same_website(record, website):\n        return False",
        "    if False:\n        return False",
        "an update reuses the facts of another company with the same name",
    ),
    (
        "firmfinds/research/update.py",
        "return usable and since_last >= UPDATE_AFTER and since_full < FULL_AFTER",
        "return usable and since_last >= UPDATE_AFTER",
        "updates go on for months without full research",
    ),
    (
        "firmfinds/research/checks.py",
        "return wrong_amounts | wrong_currency | "
        "(numbers_outside_amounts(text) - known - backed_in_full)",
        "return wrong_amounts | wrong_currency",
        "an invented figure with no unit is kept",
    ),
    (
        "firmfinds/research/checks.py",
        "        if in_another_currency(value, currency, known)\n",
        "        if False\n",
        "$500,000,000 is accepted for a fact of €500,000,000",
    ),
    (
        "firmfinds/research/checks.py",
        "    if invented := invented_numbers(bullet.text, fact_numbers, pages):\n",
        "    if invented := set():\n",
        "a deal's invented figure reaches the brief",
    ),
    (
        "firmfinds/research/checks.py",
        "    return {number for number in unsupported if bare_digits(number) not in on_a_page}",
        "    return unsupported",
        "a true number written 82,6 on its page removes the line",
    ),
    (
        "firmfinds/research/checks.py",
        "                    add_figure_sources(bullet, facts, by_id)\n",
        "                    pass\n",
        "a financial figure cites a page that doesn't print it",
    ),
    (
        "firmfinds/research/checks.py",
        "                and digits in digit_runs(source.content)\n",
        "",
        "a page that doesn't print the figure is added as its source",
    ),
    (
        "firmfinds/research/checks.py",
        "return rounded[0] if len(rounded) == 1 else match.group(0)",
        "return rounded[0] if rounded else match.group(0)",
        "a rounded figure that fits two sourced amounts becomes one of them",
    ),
    (
        "firmfinds/research/checks.py",
        "                bullet.text = restore_rounded_amounts(bullet.text, facts)\n",
        "                pass\n",
        "a true rounded figure loses its whole line",
    ),
]

# The security cycle's fixes (2026-11-09).
FAKE_BUGS += [
    (
        "firmfinds/accounts/usage.py",
        "            >= pool.all_guests_per_day\n        ):\n            return (",
        "            >= 10**9\n        ):\n            return (",
        "a guest script takes the whole day's uses from accounts",
    ),
    (
        "firmfinds/accounts/usage.py",
        "        if pool.spends_credits and "
        "(self.searching_paused() if paused is None else paused):",
        "        if False:",
        "research starts with no credits left for a sheet",
    ),
    (
        "firmfinds/accounts/usage.py",
        '    return make_conninfo(database_url, sslmode="require")',
        "    return database_url",
        "the database connection can fall back to plain text",
    ),
    (
        "firmfinds/web/app.py",
        '    if is_api and request.headers.get("sec-fetch-site") == "cross-site":',
        "    if False:",
        "another website can start a run in a visitor's browser",
    ),
    (
        "firmfinds/web/app.py",
        '"no-store" if is_api else "no-cache"',
        '"no-cache"',
        "a browser or cache may keep a copy of a personal answer",
    ),
    (
        "firmfinds/web/pages.py",
        """    scripts = " ".join(["'self'", *outside_scripts()])""",
        '''    scripts = "'self' https://cdn.jsdelivr.net"''',
        "any package on the CDN may run in the page",
    ),
    (
        "firmfinds/web/sheet_html.py",
        "        elif part and not in_link:",
        "        elif part:",
        "a link is written inside another link's text",
    ),
    (
        "firmfinds/accounts/sign_in.py",
        '        if claims.get("is_anonymous"):',
        "        if False:",
        "an anonymous Supabase sign-in counts as an account with its own uses",
    ),
    (
        "firmfinds/accounts/sign_in.py",
        "timeout=KEYS_TIMEOUT",
        "timeout=30",
        "a Supabase that hangs holds every signed-in request for 30 seconds",
    ),
    (
        "firmfinds/accounts/usage.py",
        "            if left < reserve:",
        "            if False:",
        "the dashboard doesn't say when research is paused for everyone",
    ),
    (
        "firmfinds/web/routes/dashboard.py",
        "            usage.limits(),\n",
        "            [],\n",
        "the dashboard never says a limit is stopping people",
    ),
    # Prep for a job (2026-11-16)
    (
        "firmfinds/prep/posting.py",
        'return value if len(value) <= MAX_FIELD_CHARS and on_page(value, page) else ""',
        'return value if len(value) <= MAX_FIELD_CHARS else ""',
        "a company or role the posting never states is shown as read from it",
    ),
    (
        "firmfinds/prep/posting.py",
        'if not before.isalnum() and not (after.isalnum() or after in "+#"):',
        "if position >= 0:",
        "a skill is read out of the middle of another word (R in React)",
    ),
    (
        "firmfinds/prep/posting.py",
        "if not on_page(quote, page) or not (currency := CURRENCY.search(quote)):",
        "if not (currency := CURRENCY.search(quote)):",
        "pay the AI made up is shown as the posting's",
    ),
    (
        "firmfinds/prep/posting.py",
        "if not on_page(quote, page) or not DEADLINE_WORDS.search(quote):",
        "if not on_page(quote, page):",
        "the date a job was posted is shown as its deadline",
    ),
    (
        "firmfinds/prep/posting.py",
        'if host == "jobs.lever.co" and',
        'if "jobs.lever.co" in host and',
        "a look-alike address is taken for a careers board's",
    ),
    (
        "firmfinds/prep/pack.py",
        "if invented := number_keys(text) - known_numbers:",
        "if invented := set():",
        "a talking point with an invented figure stays in a prep pack",
    ),
    (
        "firmfinds/prep/pack.py",
        "if invented := names_in(text) - known_words:",
        "if invented := set():",
        "a talking point naming an invented product or person stays",
    ),
    (
        "firmfinds/prep/pack.py",
        "if not question and all(facts[n - 1].from_posting for n in item.facts):",
        "if question and all(facts[n - 1].from_posting for n in item.facts):",
        "a talking point resting on no fact stays, and plain questions go",
    ),
    (
        "firmfinds/prep/pack.py",
        'elif check.verdict != "supported":',
        'elif check.verdict == "contradicted":',
        "a talking point the AI check found unsupported stays",
    ),
    (
        "firmfinds/prep/pack.py",
        "if len(shared) < MIN_SHARED_WORDS:",
        "if len(shared) < 0:",
        "a talking point unrelated to the fact it cites stays",
    ),
    (
        "firmfinds/accounts/prep_packs.py",
        '(r for r in self.rows if r["user_id"] == user_id and r["id"] == pack_id), None',
        '(r for r in self.rows if r["id"] == pack_id), None',
        "one account opens or deletes another's prep sheet",
    ),
    (
        "firmfinds/accounts/prep_packs.py",
        'extra = {r["id"] for r in mine[MAX_SAVED:]}',
        "extra: set[int] = set()",
        "an account's prep sheets pile up with no limit",
    ),
    (
        "firmfinds/web/static/prep.js",
        'prepBox("bar").classList.toggle("posting", given !== "" && !LINK_ONLY.test(given));',
        'prepBox("bar").classList.toggle("posting", false);',
        "a pasted posting is squeezed into the home page's one-line bar",
    ),
    # The home page (2026-11-17; at / since the old tools were removed).
    (
        "firmfinds/web/pages.py",
        'MOVED_TO_HOME = ("/new", "/prep", ',
        'MOVED_TO_HOME = ("/new", ',
        "an old link to Prep for a job shows the page-not-found screen",
    ),
    (
        "firmfinds/web/static/app.js",
        'const contentAddresses = ["/", "/about", "/legal"];',
        'const contentAddresses = ["/about", "/legal"];',
        "Back to the home page from Settings leaves an empty page",
    ),
    (
        "firmfinds/web/pages.py",
        '"Sign in to keep your prep sheets on every device.",\n        listed=False,',
        '"Sign in to keep your prep sheets on every device.",',
        "the sign-in address is offered to search engines",
    ),
    (
        "firmfinds/web/runs.py",
        "if kept is None or kept[1] != owner or self.clock() - kept[0] >= self.seconds:",
        "if kept is None or self.clock() - kept[0] >= self.seconds:",
        "a posting read by one person builds a pack for another",
    ),
    (
        "firmfinds/web/routes/prep.py",
        '    server.use(visitor, "lookup")\n    try:\n        log = RunLog("posting"',
        '    try:\n        log = RunLog("posting"',
        "reading job postings (an AI call each) has no limit",
    ),
    (
        "firmfinds/web/routes/prep.py",
        "if previous and not full and datetime.now(UTC) - previous[1] < UPDATE_AFTER:",
        "if previous and not full:",
        "a prep pack is cut from a brief that is weeks old",
    ),
    (
        "firmfinds/web/routes/account.py",
        "        server.packs.delete_all(user_id)\n",
        "",
        "deleting an account leaves its prep packs",
    ),
    (
        "firmfinds/accounts/settings.py",
        '        self.store.run("DELETE FROM prep_packs WHERE user_id = %s", (user_id,))\n',
        "",
        "deleting an account leaves its prep packs in the database",
    ),
    # Prep for a job, one box and questions that fit the job (2026-11-17)
    (
        "firmfinds/prep/posting.py",
        "if text and len(text) < MIN_TEXT_CHARS:",
        "if False:",
        "a company and a title pasted alone are read as if they were a posting",
    ),
    (
        "firmfinds/prep/pack.py",
        "return [row for row in all_job_rows(posting) if row[1]]",
        "return all_job_rows(posting)",
        "the job section fills with empty rows again",
    ),
    (
        "firmfinds/prep/pack.py",
        "    if MONEY.search(item.text) and (not asked_of_you or about_company):",
        "    if False:",
        "an intern is told to ask about revenue figures",
    ),
    (
        "firmfinds/prep/pack.py",
        "if draws_on_company(item, facts) and company_questions >= allowed:",
        "if False:",
        "every question is about company news instead of the job",
    ),
    # Practice interview (2026-11-19)
    (
        "firmfinds/web/static/practice.js",
        "const TIME_STEP_SECONDS = 10;",
        "const TIME_STEP_SECONDS = 1;",
        "the speaking time flickers to the second as each word is typed",
    ),
    (
        "firmfinds/web/static/practice.js",
        '  { upTo: 120, tone: "good", say: "a good length" },',
        '  { upTo: 1200, tone: "good", say: "a good length" },',
        "a ten-minute answer is called a good length",
    ),
    (
        "firmfinds/prep/practice.py",
        '        if name == "specific" and part.shown and not names_a_fact(part.quote, facts):',
        "        if False:",
        '"a great company" counts as naming something specific to it',
    ),
    (
        "firmfinds/prep/practice.py",
        "    if not parts[0].shown and facts:",
        "    if False:",
        "an answer with nothing specific gets no fact to use",
    ),
    (
        "firmfinds/prep/practice.py",
        "    if check.shown and in_answer(quote, answer):",
        "    if check.shown:",
        "the feedback credits words the person never wrote",
    ),
    (
        "firmfinds/prep/practice.py",
        '    follow_up = tidy(review.follow_up) if allowed else ""',
        "    follow_up = tidy(review.follow_up)",
        "a follow-up's answer gets another follow-up, without end",
    ),
    (
        "firmfinds/prep/practice.py",
        "        score=1 + sum(part.shown for part in parts),\n        parts=parts,",
        "        score=5,\n        parts=parts,",
        "every answer gets a perfect score",
    ),
    (
        "firmfinds/web/routes/practice.py",
        "    if problem := answer_problem(sent.answer):",
        "    if False:",
        "a one-word answer uses up a practice answer and an AI call",
    ),
    # The interview parts (2026-11-19)
    (
        "firmfinds/prep/pack.py",
        "            title = source_title(pages.titles.get(found.url) or found.url)",
        "            title = one_line(pages.titles.get(found.url) or found.url)",
        "a company page's title can point its citation to another site",
    ),
    (
        "firmfinds/prep/company_pages.py",
        "    if len(stems_of(text) & stems_of(quote)) < MIN_SHARED_WORDS:",
        "    if False:",
        "a value is shown with a quote that says something else",
    ),
    (
        "firmfinds/prep/company_pages.py",
        "    return own and not others and not JOB_AD.search(url)",
        "    return own and not JOB_AD.search(url)",
        "a candidate's forum post is shown as the company's own interview process",
    ),
    (
        "firmfinds/prep/company_pages.py",
        "    found.checked = every_search_ran",
        "    found.checked = True",
        "a site that couldn't be searched is said to state no values",
    ),
    (
        "firmfinds/prep/pack.py",
        'brief_line(OLD_EMAIL.sub("", line[2:]), shared)',
        "brief_line(line[2:], shared)",
        "an email from a brief saved before contacts went reaches a sheet",
    ),
    (
        "firmfinds/prep/pack.py",
        "    specifics = (names | numbers) - company_names - COMMON_TITLE_WORDS",
        "    specifics = names | numbers",
        "a note about something the sheet doesn't show stays because it names the company",
    ),
    (
        "firmfinds/prep/company_pages.py",
        "    if LINK_OR_CITATION.search(text) or plain(quote) not in on_page:",
        "    if LINK_OR_CITATION.search(text):",
        "a value or interview step the company's page never says is shown as its words",
    ),
    (
        "firmfinds/prep/company_pages.py",
        "        own = [result for result in results if on_site(result.url, domain)]",
        "        own = results",
        "values and interview steps are read from review sites, not the company's own pages",
    ),
    (
        "firmfinds/prep/pack.py",
        "    shown = list(dict.fromkeys([*fits[:1], *heads[:1]]))",
        "    shown = list(dict.fromkeys([*fits, *heads, *people]))",
        "People to know lists every executive again, not the two who matter to the job",
    ),
    (
        "firmfinds/prep/pack.py",
        "talk_facts = [*pack.facts, *job_lines(posting)]",
        "talk_facts = list(pack.facts)",
        "the AI never sees the posting, so questions can't be about the job",
    ),
    # The prep-only site: the four old tools removed (2026-11-17).
    (
        "firmfinds/web/routes/saved.py",
        "        deleted = server.packs.delete_all(user_id)\n"
        "        server.briefs.delete_all(user_id)\n",
        "        deleted = server.packs.delete_all(user_id)\n",
        "Delete all my prep sheets keeps the company research behind them",
    ),
    (
        "firmfinds/web/static/app.js",
        "  if (contentPage) contentPage.hidden = onSettingsPage;\n",
        "  if (contentPage) contentPage.hidden = false;\n",
        "Settings opens below the home page and its sheet instead of in their place",
    ),
    (
        "firmfinds/web/pages.py",
        'FirmFinds account to keep your prep sheets on every device.",\n'
        '        listed=False,\n        content="home.html",',
        'FirmFinds account to keep your prep sheets on every device.",\n        listed=False,',
        "a link to Create an account opens over an empty page",
    ),
    (
        "firmfinds/web/static/menu.js",
        "!onHomePage() && !outlineSections().length;",
        "!onHomePage();",
        "on a phone, About and Privacy lose their sections in the menu",
    ),
]

# What the audit of 2026-11-20 fixed.
FAKE_BUGS += [
    (
        "firmfinds/web/runs.py",
        "    try:\n        check_unless_listed(start, services, known)\n",
        "    record_use()\n    try:\n        check_unless_listed(start, services, known)\n",
        "a website that isn't the company's costs one of the hour's uses again",
    ),
    (
        "firmfinds/web/server.py",
        '            if self.usage.try_start(visitor, "lookup"):\n'
        '                self.usage.try_start(visitor, "research")\n',
        "            pass\n",
        "trying wrong websites is free and has no limit",
    ),
    (
        "firmfinds/web/static/prep.js",
        'error: (problem) => problem.field === "website" && askForWebsite(problem),',
        "error: () => {},",
        "a wrong website named by the posting leaves no box to correct it",
    ),
    (
        "firmfinds/accounts/prep_packs.py",
        '        mine.sort(key=lambda r: r["saved_at"], reverse=True)\n'
        "        return [text for r in mine",
        "        return [text for r in mine",
        "Download all puts the sheets in no order",
    ),
    (
        "firmfinds/web/static/practice.js",
        'box.value = [before, words.trim()].filter(Boolean).join(" ").slice(0, MAX_ANSWER_CHARS);',
        'box.value = [before, words.trim()].filter(Boolean).join(" ");',
        "a long spoken practice answer goes past the limit the server allows",
    ),
    (
        "firmfinds/web/app.py",
        '    return JSONResponse({"error": UNREADABLE_REQUEST}, status_code=422)',
        '    return JSONResponse({"detail": "Unprocessable"}, status_code=422)',
        "a request in the wrong form says FirmFinds may be waking up",
    ),
    (
        "firmfinds/research/checks.py",
        "        if not any(character.isalpha() for character in name):\n",
        "        if False:\n",
        "a People line with no name stays in the brief",
    ),
    (
        "firmfinds/research/leaders.py",
        "        if not name.split():\n",
        "        if False:\n",
        "a People line with no name fails the whole run",
    ),
    (
        "firmfinds/prep/pack.py",
        "    pack.notes = with_backup_note(pack.notes, llm.backup_note(is_sheet_step))\n",
        "",
        "a backup model writing the talking points goes unsaid",
    ),
    (
        "firmfinds/research/graph.py",
        "backup_note = runtime.context.llm.backup_note(is_research_step)",
        "backup_note = runtime.context.llm.backup_note()",
        "the brief's note also claims the sheet's own steps",
    ),
    (
        "firmfinds/accounts/usage.py",
        "        paused = self.pool_for(kind).spends_credits and self.searching_paused()\n"
        "        with self.lock:\n"
        "            if refusal := self.refusal(person, kind, paused):",
        "        with self.lock:\n            if refusal := self.refusal(person, kind):",
        "every lookup and practice answer waits while Tavily's count is read",
    ),
    (
        "firmfinds/accounts/usage.py",
        "        if due and self.asking.acquire(blocking=False):\n"
        "            try:\n"
        "                answer = self.ask_tavily()\n"
        "                if answer is not None:\n"
        "                    self.left = answer\n"
        "                self.ask_again_at = self.clock() + (300 if answer is not None else 60)\n"
        "            finally:\n"
        "                self.asking.release()\n",
        "        if due:\n"
        "            answer = self.ask_tavily()\n"
        "            if answer is not None:\n"
        "                self.left = answer\n"
        "            self.ask_again_at = self.clock() + (300 if answer is not None else 60)\n",
        "requests arriving together all read Tavily's count, which refuses frequent reads",
    ),
    (
        "firmfinds/jobs/sources.py",
        "        with open_public_page(request, TIMEOUT_SECONDS) as response:\n",
        "        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:\n",
        "a careers board's answer can lead the server into its own network",
    ),
    (
        "firmfinds/research/wikipedia.py",
        "    with open_public_page(request, TIMEOUT_SECONDS) as response:\n",
        "    with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:\n",
        "Wikipedia's answer can lead the server into its own network",
    ),
    (
        "firmfinds/web/app.py",
        "        threading.Thread(target=shared_searches.forget_old, daemon=True).start()\n",
        "        pass\n",
        "after a quiet spell, search results stay well past a day",
    ),
    (
        "firmfinds/core/shared_searches.py",
        "            return\n        self.forget_old()\n",
        "            return\n",
        "search results over a day old are never deleted while the server runs",
    ),
    (
        "firmfinds/web/static/band.js",
        "    new MutationObserver(readColor).observe(root, {\n"
        "      attributes: true,\n"
        '      attributeFilter: ["data-theme", "data-contrast"],\n'
        "    });\n",
        "    new MutationObserver(readColor).observe(root, { attributes: true });\n",
        "the dotted band redraws every dot as the page scrolls",
    ),
    (
        "firmfinds/web/static/prep.js",
        '  setPrepLookup(problem.message, "warn");\n',
        '  setPrepLookup("");\n',
        "a wrong website's message shows only below the landing, out of sight",
    ),
    (
        "firmfinds/web/static/prep.js",
        '  if (!onScreen(box) || !onScreen(prepBox("lookup"))) {\n'
        '    prepBox("lookup").scrollIntoView({ block: "center", behavior: scrollMotion() });\n'
        "  }\n",
        "",
        "after a long pasted posting, a wrong website's message stays below the screen",
    ),
    (
        "firmfinds/web/static/practice.js",
        '  row.append(button, element("span", "hint", practiceLength(pack, items)));\n',
        '  row.append(button, element("span", "hint", `${items.length} questions`));\n',
        "the practice hint counts a question the list doesn't show",
    ),
    (
        "firmfinds/prep/posting.py",
        " or on_host(\n        website, NOT_A_COMPANY_SITE\n    ):",
        " or any(\n"
        "        domain_of(website).endswith(host) for host in NOT_A_COMPANY_SITE\n"
        "    ):",
        "a job page naming netflix.com as its employer's site loses it to a lookup",
    ),
    (
        "firmfinds/prep/posting.py",
        r'r"|(?:\bper|\ban?|\beach|\bevery|/)[\s-]*"',
        r'r"|(?:\bper|\ban?|\beach|\bevery|/|-)[\s-]*"',
        "a 10-week internship's $8,000 stipend shows as $8,000 a week",
    ),
    (
        "firmfinds/prep/posting.py",
        '    "two weeks": "every two weeks",',
        '    "two weeks": "a week",',
        "pay every two weeks shows as pay a week",
    ),
    (
        "firmfinds/jobs/sources.py",
        '    if TWO_WEEKS.search(said):\n        return "two weeks"\n',
        "",
        "a careers board's $2,000 every two weeks shows as $2,000 a year",
    ),
    (
        "firmfinds/prep/posting.py",
        "        or (BETWEEN.search(quote[: first[1]]) and AND_BETWEEN.fullmatch(joined))\n",
        "",
        '"between $110,000 and $130,000" shows only $110,000, as if it were the pay',
    ),
    (
        "firmfinds/prep/posting.py",
        r'RANGE_BETWEEN = re.compile(rf"{FIRST_RATE}{JOIN_MARKS}(?:-|to){JOIN_MARKS}")',
        r'RANGE_BETWEEN = re.compile(rf"{JOIN_MARKS}(?:-|to){JOIN_MARKS}")',
        '"$18.50/hr - $22.00/hr" shows only $18.50 an hour',
    ),
    (
        "firmfinds/prep/posting.py",
        "    if UP_TO.search(before):\n        return None, first[0]\n",
        "",
        '"Up to $40/hr" shows as exactly $40 an hour',
    ),
    (
        "firmfinds/prep/pack.py",
        r'    ("experienced", re.compile(r"\b(?:senior|sr|staff|principal|director|head|vp)\b"',
        r'    ("experienced", re.compile(r"\b(?:senior|sr|staff|principal|director|head|vp'
        r'|lead|manager)\b"',
        "a new grad's sheet asks questions for an experienced hire",
    ),
    (
        "firmfinds/web/static/practice.js",
        "    if (screen !== practiceScreen) return; // moved on meanwhile\n",
        "",
        'a review that comes back after Skip covers the next screen ("Question 3 of 2")',
    ),
    (
        "firmfinds/web/static/app.js",
        "  if (contentAddresses.includes(location.pathname) && !ownContent) "
        "return location.reload();",
        "  if (contentAddresses.includes(location.pathname)) return location.reload();",
        "coming back from Settings loses a prep sheet still being built, and its use",
    ),
    (
        "firmfinds/web/static/app.js",
        "  else document.title = serverTitle;\n",
        "",
        "back on the home page from Settings, the browser tab still says Settings",
    ),
    (
        "firmfinds/web/static/menu.js",
        "  const page = shownContent();\n",
        "  const page = contentPage;\n",
        "Settings lists the sections of the page hidden behind it",
    ),
    (
        "firmfinds/web/sheet_html.py",
        "        if quote and contact_detail_in(quote):\n",
        "        if False:\n",
        "a cited page's planted email or phone number shows in a hover quote",
    ),
]


# A fake bug can make a test wait forever (with the one-run lock off, a test waited for a
# second run): a hang counts as caught. Restoring the file must survive being stopped too.
# The limit is well above a whole run of the tests (about 170 s with the browser tests on
# 2026-11-18), so a slow laptop can't pass off a missed fake bug as a hang.
TEST_TIMEOUT_SECONDS = 600

FAST_TESTS = ["-m", "not e2e"]
# Only a real browser runs the page's own files, so a fake bug in one is checked by the
# browser tests, plus the page checks that read the files' text (tests/web).
PAGE_TESTS = ["tests/e2e", "tests/web"]


def tests_for(file: str) -> list[str]:
    return PAGE_TESTS if file.startswith("firmfinds/web/static/") else FAST_TESTS


def run_tests(selection: list[str]) -> bool:
    """True if the chosen tests pass (so the fake bug went unnoticed); [] runs them all."""
    try:
        result = subprocess.run(
            [sys.executable, "-m", "pytest", "-x", "-q", "-p", "no:cacheprovider", *selection],
            capture_output=True,
            text=True,
            timeout=TEST_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired:
        return False
    return result.returncode == 0


def restore_on_stop(path: Path, text: str) -> None:
    """If this run is stopped (Ctrl+C or a time limit), put the real code back first."""

    def handler(_signum, _frame):
        path.write_text(text)
        raise SystemExit(f"Stopped; {path} restored.")

    signal.signal(signal.SIGTERM, handler)
    signal.signal(signal.SIGINT, handler)


def main() -> int:
    if not run_tests([]):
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
            missed = run_tests(tests_for(file))
        finally:
            path.write_text(text)
        print(f"{number:2}. {'SURVIVED' if missed else 'caught  '}  {effect}")
        if missed:
            survived.append(effect)
    tried = len(FAKE_BUGS) - skipped
    print(f"\n{tried - len(survived)}/{tried} fake bugs caught ({skipped} skipped).")
    if skipped:
        print("Skipped fake bugs test nothing: update them to today's code.")
    return 1 if survived or skipped else 0


if __name__ == "__main__":
    raise SystemExit(main())
