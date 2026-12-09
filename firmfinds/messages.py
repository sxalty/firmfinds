"""Every message a visitor can get when something can't be done, in one place.

Each says what happened, then what to do: "Couldn't read that link: the site needs a
sign-in… Copy the whole posting from the page and paste it instead." A message with a
number or a name in it is a template, filled in with .format() where those are known.
The page's own messages (when it can't reach the server, and what it checks before
asking) are in the Messages part of web/static/app.js; those both sides show read the same, which
tests/web/test_same_in_both.py checks.
"""


def try_again(what: str) -> str:
    """For a service that didn't answer, which may next time: "Couldn't reach your
    settings right now. Please try again in a minute." """
    return f"Couldn't {what} right now. Please try again in a minute."


# ----- A job link or pasted posting (prep/posting.py, web/routes/prep.py) -----

NOTHING_GIVEN = "Paste the job's link or the whole posting."
BAD_LINK = "Paste the job's full link, starting with https://."
TEXT_TOO_LONG = "That text is too long. Paste just the posting, up to {limit:,} characters."
# {what}: "The pasted text" or "Company names".
PLAIN_ONLY = "{what} can only contain letters, numbers, and punctuation."
TOO_SHORT = (
    "That's too short to be a posting. Paste the job's link, or copy the whole posting: "
    "its title, the company, and what the job involves."
)
UNREADABLE = (
    "Couldn't read that link: the site needs a sign-in, builds its page in the browser, "
    "or asks robots to stay away. Copy the whole posting from the page and paste it instead."
)
# A link that no longer opens its posting: the board has no such job, the page is missing,
# it redirects elsewhere (a careers page, the company's job list), or it says the job is gone.
CLOSED = (
    "That posting looks closed: its link no longer opens it. If you saved the posting's "
    "text, paste it instead."
)
# Read, but no job title in it: often a careers page's menus copied before clicking into a
# posting shown in a frame, or a page that holds only the site's navigation.
NO_JOB_TITLE = (
    "FirmFinds couldn't find a job title in that. Click inside the posting, select all, "
    "copy, and paste it here."
)
# A run's outcome asked for after the stream dropped, no longer held (web/runs.py,
# RunResults): over 10 minutes have passed, or the server restarted.
RUN_GONE = (
    "This prep sheet can't be fetched anymore. If you were signed in, look for it in Your "
    "prep sheets; if it isn't there, please build it again."
)
# The posting read a moment ago is no longer held (web/routes/prep.py, server.postings).
READ_AGAIN = "That posting needs to be read again. Please press the button once more."
POSTING_FAILED = try_again("read the posting")

# ----- The company and its website (research/graph.py) -----

NO_COMPANY = "Enter a company name."
COMPANY_TOO_LONG = "Company names must be 100 characters or fewer."
NOT_A_WEBSITE = "“{typed}” doesn't look like a website, e.g. datadoghq.com."
WRONG_WEBSITE = (
    "{domain} doesn't mention “{company}”, so it may be another company's website. Check the "
    "website, or clear it and we'll find it."
)

# ----- Building a prep sheet (web/runs.py, research/graph.py) -----

# One run per person, in this tab or another (the page says the same: STILL_RUNNING).
BUSY = "Your prep sheet is still running. Please wait for it to finish, then try again."
# A guest counts by network, so on shared Wi-Fi (a campus, a café) the run may be another's.
BUSY_ON_NETWORK = (
    "A prep sheet from your network is still being built: yours, or on shared Wi-Fi someone "
    "else's. Please try again in a minute, or sign in to build your own."
)
FULL = "FirmFinds is busy with other people's prep sheets. Please try again in a minute."
# Any sheet or website lookup that couldn't finish: no search results, no brief written,
# no sheet cut from it, or anything unexpected. The visitor's next step is the same.
RUN_FAILED = (
    "FirmFinds couldn't finish this: the web search or the AI may be busy. "
    "Please try again in a few minutes."
)
NOT_SET_UP = "The app isn't set up yet: {problem}"
SEARCH_LIMIT = "This search hit its free-tier limit ({problem}). Try again later."

# ----- Uses and limits (accounts/usage.py, web/server.py) -----

TOO_MANY_REQUESTS = "Too many requests. Please wait a minute, then try again."
USES_UNREACHABLE = try_again("check your remaining uses")
MY_LIMIT = "You've used your {allowed} {what} for this hour. The next one comes back in {wait}."
# What a guest out of uses can do, after either of the next two.
SIGN_IN_FOR_OWN = " Sign in for your own {per_account} an hour."
GUEST_LIMIT = MY_LIMIT + SIGN_IN_FOR_OWN
# The guests' shared hourly or daily allowance.
GUESTS_LIMIT = "The {what} guests share are used up for now." + SIGN_IN_FOR_OWN
# {per} is "an hour" or "a day"; {when} is "later this hour" or "tomorrow".
EVERYONE_LIMIT = (
    "The app allows {allowed} {what} {per} for everyone together, and they're used up. "
    "Please try again {when}."
)
# The AI isn't answering (ai/health.py): a sheet would spend its searches, then fail.
AI_PAUSED = (
    "New prep sheets are paused: the AI that writes them isn't answering. Please try again in "
    "10 minutes."
)
SEARCHING_PAUSED = (
    "New prep sheets are paused: FirmFinds has used this month's free web searches. They "
    "work again when the monthly allowance resets."
)

# ----- Practice interview (prep/practice.py, web/routes/practice.py) -----

# Short for any question: "Why this company?" has no example to give.
ANSWER_TOO_SHORT = "Write a little more first: a sentence or two."
PRACTICE_FAILED = try_again("review your answer") + " Your answer is still here."

# ----- Saved prep sheets, settings and the account (web/routes/, web/server.py) -----

SIGN_IN_TO_SAVE = "Sign in, and the prep sheets you build are kept on every device."
PACK_NOT_FOUND = "That prep sheet isn't saved anymore. It may have been removed on another device."
CLAIM_GONE = "This prep sheet couldn't be saved to your account. Copy or download it to keep it."
# The database didn't answer: saved sheets, settings, deleting the account, the dashboard.
ACCOUNT_UNAVAILABLE = try_again("reach your account")
TYPE_TO_DELETE = 'Please type "{phrase}" to confirm.'
NOT_FOUND = "Not found."

# ----- Requests the server can't take (web/app.py, web/pages.py) -----

UNREADABLE_REQUEST = "FirmFinds couldn't read that request. Please reload the page and try again."
FROM_ANOTHER_SITE = "This request came from another website, so it wasn't run."
TOO_LARGE = "That request is too large."
