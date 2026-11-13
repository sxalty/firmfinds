"""Ask your briefs: answers only from saved briefs' source quotes, fact-checked."""

from datetime import UTC, datetime

from firmfinds.accounts.briefs import SavedBriefText
from firmfinds.ask.answer import (
    MAX_PASSAGES,
    Answer,
    AnswerSentence,
    SearchWords,
    answer_question,
    clean_question,
    passages_in,
    retrieve,
)
from firmfinds.core.models import ClaimCheck, ClaimChecks
from tests.fakes import fake_services

SAVED_AT = datetime(2026, 10, 28, tzinfo=UTC)


def saved(brief_id: int, company: str, sections: dict[str, list[str]]) -> SavedBriefText:
    """A saved brief with these sections' lines; each "[n]" cites a source of this brief."""
    lines = [f"# {company}", ""]
    for title, bullets in sections.items():
        lines += [f"## {title}", ""] + bullets + [""]
    sources = {
        str(n): {"url": f"https://{company.lower()}.example/{n}", "title": f"{company} page {n}"}
        for n in range(1, 6)
    }
    brief = {"company": company, "markdown": "\n".join(lines), "sources": sources}
    return SavedBriefText(brief_id, company, SAVED_AT, brief)


RAMP = saved(
    1,
    "Ramp",
    {
        "Financial transparency": [
            "**What this means (analysis):** Growing fast.",
            "- **Reported:** Revenue: not found in the sources checked",
            "- **Reported:** Funding: Ramp closed a $500 million Series E led by Founders Fund"
            " in June 2026. [1]",
        ],
        "Growth potential (analysis, not established fact)": ["- Could expand abroad. [2]"],
        "People to know": ["- Eric Glyman, co-founder and CEO [2] · Email: eric@ramp.example [3]"],
        "How to reach them": [
            "- **Sales:**",
            "    - Email: sales@ramp.example [3]",
            "    - Phone: +1 555 0100 [4]",
        ],
        "Questions to ask": ["1. How will you spend the Series E?"],
    },
)
DATADOG = saved(
    2,
    "Datadog",
    {
        "Financial transparency": [
            "- **Reported:** Revenue: Q3 2026 revenue was $1.21 billion. [1]"
        ],
        "People to know": ["_All from [2]_", "", "- Olivier Pomel, CEO", "- David Obstler, CFO"],
        "Recent developments": [
            "- **⚠ Not fully confirmed by its source:** October 2026: Datadog opened a Tokyo"
            " office. [3]"
        ],
    },
)


class ScriptedLLM:
    """Answers each schema with the next prepared answer (or a function of what it was
    sent), and records the calls."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.calls: list[tuple[str, str]] = []

    def structured(self, schema, system, user, step):
        self.calls.append((schema.__name__, user))
        answer = self.answers.pop(0)
        return answer(user) if callable(answer) else answer


def passage_id(sent: str, quoting: str) -> int:
    """The number the answer step gave the passage with these words."""
    return int(sent.split(quoting)[0].rsplit("Passage ", 1)[1].split(" ")[0])


def test_questions_are_trimmed_and_must_be_a_sensible_length():
    assert clean_question("  who   runs Ramp? ") == "who runs Ramp?"
    assert clean_question("hi") is None
    assert clean_question("x" * 301) is None


def test_only_the_sourced_lines_of_fact_sections_are_used():
    # Not: "not found" lines, the analysis line, Growth potential, or the questions.
    passages = passages_in(RAMP)

    assert [p.text for p in passages] == [
        "Funding: Ramp closed a $500 million Series E led by Founders Fund in June 2026.",
        "Eric Glyman, co-founder and CEO · Email: eric@ramp.example",
        "Sales: Email: sales@ramp.example",
        "Sales: Phone: +1 555 0100",
    ]
    assert [s["url"] for s in passages[1].sources] == [
        "https://ramp.example/2",
        "https://ramp.example/3",
    ]
    assert passages[0].company == "Ramp" and passages[0].brief_id == 1


def test_a_section_citing_one_source_for_all_and_unconfirmed_lines_are_kept_as_such():
    passages = passages_in(DATADOG)
    people = [p for p in passages if p.section == "People to know"]

    assert [p.text for p in people] == ["Olivier Pomel, CEO", "David Obstler, CFO"]
    assert all(p.sources[0]["url"] == "https://datadog.example/2" for p in people)
    assert [p.unconfirmed for p in passages if p.section == "Recent developments"] == [True]


def test_search_words_find_what_the_question_words_alone_would_miss():
    # "raised money" shares no word with "Series E ... led by Founders Fund" but "raised";
    # with the search words, the funding fact comes first.
    passages = passages_in(RAMP) + passages_in(DATADOG)
    search = SearchWords(companies=[], words=["funding", "Series", "round", "investors"])

    chosen = retrieve(passages, "Which of my companies raised money?", search)

    assert chosen[0].text.startswith("Funding: Ramp closed")


def test_an_example_line_finds_what_the_loose_search_words_miss():
    # "losing money": the words match "money" lines; the example line in a brief's
    # wording finds the net loss (measured on real briefs, 2026-11-13: right lines
    # reaching the answer 37/44 -> 40/44).
    roblox = saved(
        4,
        "Roblox",
        {
            "Financial transparency": [
                "- **Reported:** Revenue: full year 2025 revenue was $4.9 billion. [1]",
                "- **Reported:** Profitability: full year 2025 net loss was $1.07 billion. [2]",
            ],
            "Recent developments": [
                "- October 2026: Roblox spent money on a creator tournament in Brazil. [3]",
                "- September 2026: Roblox raised money for charity at its conference. [4]",
            ],
        },
    )
    loose = SearchWords(companies=[], words=["money", "losing"])
    with_lines = loose.model_copy(update={"example_lines": ["Profitability: net loss of $X"]})
    question = "Which companies are losing money?"

    assert not retrieve(passages_in(roblox), question, loose)[0].text.startswith("Profitability")
    chosen = retrieve(passages_in(roblox), question, with_lines)
    assert chosen[0].text.startswith("Profitability: full year 2025 net loss")


def test_a_named_company_limits_the_search_to_its_brief():
    passages = passages_in(RAMP) + passages_in(DATADOG)
    search = SearchWords(companies=["Datadog"], words=["CEO", "chief executive"])

    chosen = retrieve(passages, "Who is the CEO of Datadog?", search)

    assert {p.company for p in chosen} == {"Datadog"}
    assert chosen[0].text == "Olivier Pomel, CEO"


def test_a_line_from_the_year_asked_about_comes_before_an_older_closer_match():
    # Regression (real briefs, 2026-11-13): "raised money in 2026" with one line per
    # company got Notion's 2021 Series C, which shares more words, so the answer was
    # "Not found in your briefs" though the January 2026 round was saved.
    notion = saved(
        3,
        "Notion",
        {
            "Financial transparency": [
                "- **Reported:** Funding: about $11 billion valuation in a January 2026"
                " employee tender offer led by GIC. [1]"
            ],
            "Past business deals": [
                "- October 2021: Notion completed a Series C raising $275 million, a funding"
                " round led by Coatue. [2]"
            ],
        },
    )
    search = SearchWords(companies=[], words=["raised", "funding", "round", "Series C"])

    chosen = retrieve(passages_in(notion), "Which companies raised money in 2026?", search)

    assert chosen[0].text.startswith("Funding: about $11 billion valuation in a January 2026")


def test_the_best_matching_companies_come_first_when_not_all_fit():
    # 50 saved briefs: the one that answers is the oldest, and it must not be left out.
    others = [
        saved(10 + n, f"Firm{n}", {"People to know": [f"- Pat Lee{n}, head of sales [1]"]})
        for n in range(49)
    ]
    briefs = [*others, RAMP]  # newest first, as saved
    passages = [p for brief in briefs for p in passages_in(brief)]
    search = SearchWords(companies=[], words=["funding", "Series", "round", "investors"])

    chosen = retrieve(passages, "Which of my companies raised money? Who leads sales?", search)

    assert len(chosen) == MAX_PASSAGES
    assert chosen[0].text.startswith("Funding: Ramp closed")


def test_unsupported_sentences_are_removed_and_sources_numbered_in_reading_order(tmp_path):
    llm = ScriptedLLM(
        SearchWords(companies=[], words=["funding", "CEO"]),
        lambda sent: Answer(
            sentences=[
                AnswerSentence(
                    text="Ramp raised $500 million in June 2026.",
                    passage_ids=[passage_id(sent, "Series E")],
                ),
                AnswerSentence(
                    text="Ramp is profitable.", passage_ids=[passage_id(sent, "Series E")]
                ),
                AnswerSentence(
                    text="Datadog's CEO is Olivier Pomel.",
                    passage_ids=[passage_id(sent, "Olivier Pomel, CEO")],
                ),
            ]
        ),
        ClaimChecks(
            checks=[
                ClaimCheck(claim_id=0, reason="States it.", verdict="supported"),
                ClaimCheck(claim_id=1, reason="Not stated.", verdict="not_supported"),
                ClaimCheck(claim_id=2, reason="Title only.", verdict="partly"),
            ]
        ),
    )
    services, _ = fake_services(tmp_path, llm=llm)

    answer = answer_question("Who raised money, and who runs Datadog?", [RAMP, DATADOG], services)

    assert [s["text"] for s in answer["sentences"]] == [
        "Ramp raised $500 million in June 2026.",
        "Datadog's CEO is Olivier Pomel.",
    ]
    assert [s["sources"] for s in answer["sentences"]] == [[1], [2]]
    assert answer["sources"][1]["lines"] == ["Olivier Pomel, CEO"]
    assert [s["unconfirmed"] for s in answer["sentences"]] == [False, True]
    assert answer["removed"] == 1
    assert [s["company"] for s in answer["sources"]] == ["Ramp", "Datadog"]
    # The checker reads the brief lines the sentences cite.
    assert "Series E led by Founders Fund" in llm.calls[2][1]


def test_a_question_nothing_matches_gets_no_answer_and_no_answer_call(tmp_path):
    llm = ScriptedLLM(SearchWords(companies=[], words=["chef", "kitchen", "cook"]))
    services, _ = fake_services(tmp_path, llm=llm)

    answer = answer_question("Who is the head chef?", [DATADOG], services)

    assert answer["sentences"] == [] and answer["sources"] == []
    assert [name for name, _ in llm.calls] == ["SearchWords"]


def test_a_named_company_with_no_matching_words_gets_its_overview_to_answer_from(tmp_path):
    # "Who is Datadog's head chef?": the AI reads Datadog's facts and finds no answer.
    llm = ScriptedLLM(SearchWords(companies=["Datadog"], words=["chef"]), Answer(sentences=[]))
    services, _ = fake_services(tmp_path, llm=llm)

    answer = answer_question("Who is Datadog's head chef?", [RAMP, DATADOG], services)

    assert answer["sentences"] == []
    assert [name for name, _ in llm.calls] == ["SearchWords", "Answer"]  # no fact check
    assert "Olivier Pomel" in llm.calls[1][1] and "Ramp" not in llm.calls[1][1]


def test_an_answer_left_only_in_the_notes_is_asked_for_again(tmp_path):
    # Regression (2026-11-13): about 1 answer in 6 named the CEOs in its notes but had no
    # sentences, and the page said "Not found in your briefs".
    def ceo_sentence(sent: str) -> Answer:
        assert 'Your notes were: "Datadog\'s CEO is Olivier Pomel."' in sent
        quoted = passage_id(sent, "Olivier Pomel")
        return Answer(
            sentences=[AnswerSentence(text="Olivier Pomel is Datadog's CEO.", passage_ids=[quoted])]
        )

    llm = ScriptedLLM(
        SearchWords(companies=[], words=["CEO"]),
        Answer(notes="Datadog's CEO is Olivier Pomel.", sentences=[]),
        ceo_sentence,
        ClaimChecks(checks=[ClaimCheck(claim_id=0, reason="Stated.", verdict="supported")]),
    )
    services, _ = fake_services(tmp_path, llm=llm)

    answer = answer_question("Who is the CEO of each of my companies?", [DATADOG], services)

    assert [s["text"] for s in answer["sentences"]] == ["Olivier Pomel is Datadog's CEO."]
    assert [name for name, _ in llm.calls] == ["SearchWords", "Answer", "Answer", "ClaimChecks"]


def test_notes_saying_nothing_answers_are_not_asked_again(tmp_path):
    llm = ScriptedLLM(
        SearchWords(companies=[], words=["funding"]),
        Answer(notes="No company in the passages raised money in 2026.", sentences=[]),
    )
    services, _ = fake_services(tmp_path, llm=llm)

    answer = answer_question("Which companies raised money in 2026?", [RAMP], services)

    assert answer["sentences"] == []
    assert [name for name, _ in llm.calls] == ["SearchWords", "Answer"]


def test_notes_naming_a_company_are_asked_for_again_even_with_a_not_in_them(tmp_path):
    # Regression (2026-11-13): nine October events were in the notes, which also said
    # "Notion had not set an IPO date", and a check for "no"/"not" skipped the retry.
    notes = "Datadog opened a Tokyo office in October 2026. Datadog had not filed anything."
    llm = ScriptedLLM(
        SearchWords(companies=[], words=["October"]),
        Answer(notes=notes, sentences=[]),
        lambda sent: Answer(
            sentences=[
                AnswerSentence(
                    text="Datadog opened a Tokyo office in October 2026.",
                    passage_ids=[passage_id(sent, "Tokyo")],
                )
            ]
        ),
        ClaimChecks(checks=[ClaimCheck(claim_id=0, reason="Stated.", verdict="supported")]),
    )
    services, _ = fake_services(tmp_path, llm=llm)

    answer = answer_question("What happened in October 2026?", [DATADOG], services)

    assert [s["text"] for s in answer["sentences"]] == [
        "Datadog opened a Tokyo office in October 2026."
    ]


def test_an_empty_search_plan_is_asked_for_once_more(tmp_path):
    # 2026-11-13: "What happened in October 2026?" got no words and no example lines in
    # 2 of 4 runs.
    llm = ScriptedLLM(
        SearchWords(companies=[], words=[]),
        SearchWords(companies=[], words=["chef"]),
    )
    services, _ = fake_services(tmp_path, llm=llm)

    answer_question("Who is the head chef?", [DATADOG], services)

    assert [name for name, _ in llm.calls] == ["SearchWords", "SearchWords"]


def test_sentences_about_the_passages_rather_than_the_companies_are_dropped(tmp_path):
    # Measured 2026-10-29: "The passages do not name the CEO of Erikson." [1]
    llm = ScriptedLLM(
        SearchWords(companies=[], words=["CEO"]),
        Answer(
            sentences=[AnswerSentence(text="The passages do not name Ramp's CFO.", passage_ids=[0])]
        ),
    )
    services, _ = fake_services(tmp_path, llm=llm)

    assert answer_question("Who is the CFO?", [RAMP], services)["sentences"] == []


def test_sentences_citing_no_given_passage_are_dropped_before_the_check(tmp_path):
    llm = ScriptedLLM(
        SearchWords(companies=["Datadog"], words=["revenue"]),
        Answer(sentences=[AnswerSentence(text="Datadog makes $9 billion.", passage_ids=[42])]),
    )
    services, _ = fake_services(tmp_path, llm=llm)

    answer = answer_question("What is Datadog's revenue?", [DATADOG], services)

    assert answer["sentences"] == []
    assert len(llm.calls) == 2  # no fact check needed: nothing was left to check
