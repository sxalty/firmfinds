"""Every message a visitor can get when something can't be done, in one place.

Each says what happened, then what to do: "Couldn't read that link: the site needs a
sign-in… Copy the whole posting from the page and paste it instead." A message with a
number or a name in it is a template, filled in with .format() where those are known.
The page's own messages (when it can't reach the server) are at the top of
web/static/app.js.
"""


def try_again(what: str) -> str:
    """For a service that didn't answer, which may next time: "Couldn't reach your
    settings right now. Please try again in a minute." """
    return f"Couldn't {what} right now. Please try again in a minute."


# ----- A job link or pasted posting (prep/posting.py, web/routes/prep.py) -----

NOTHING_GIVEN = "Paste the job's link or the whole posting."
BAD_LINK = "Paste the job's full link, starting with https://."
TEXT_TOO_LONG = "That text is too long. Paste just the posting, up to {limit:,} characters."
TEXT_NOT_PLAIN = "The pasted text can only contain letters, numbers, and punctuation."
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
# The posting read a moment ago is no longer held (web/routes/prep.py, server.postings).
READ_AGAIN = "That posting needs to be read again. Please press the button once more."
POSTING_FAILED = try_again("read the posting")

# ----- The company and its website (research/graph.py) -----

NO_COMPANY = "Enter a company name."
COMPANY_TOO_LONG = "Company names must be 100 characters or fewer."
COMPANY_NOT_PLAIN = "Company names can only contain letters, numbers, and punctuation."
NOT_A_WEBSITE = "“{typed}” doesn't look like a website, e.g. datadoghq.com."
WRONG_WEBSITE = (
    "{domain} doesn't mention “{company}”, so it may be another company's website. Check the "
    "website, or clear it and we'll find it."
)

# ----- Building a prep sheet (web/runs.py, research/graph.py) -----

BUSY = "Your other prep sheet is still running. Please wait for it to finish, then try again."
FULL = "FirmFinds is busy with other people's prep sheets. Please try again in a minute."
NO_SOURCES = (
    "We couldn't reach the web search, so there was nothing to research. "
    "Please try again in a few minutes."
)
NOTHING_WRITTEN = (
    "The AI couldn't write this brief (it may be busy or over its free limit). "
    "Please try again in a few minutes: the searches are saved for 24 hours, so trying "
    "again uses fewer search credits."
)
PACK_FAILED = (
    "The company was researched, but the prep sheet couldn't be put together. Please try again."
)
NOT_SET_UP = "The app isn't set up yet: {problem}"
SEARCH_LIMIT = "This search hit its free-tier limit ({problem}). Try again later."
RUN_FAILED = "Something went wrong while searching. Please try again in a minute."

# ----- Uses and limits (accounts/usage.py, web/server.py) -----

TOO_MANY_REQUESTS = "Too many requests. Please wait a minute, then try again."
USAGE_UNAVAILABLE = (
    "Couldn't check your remaining uses right now, so nothing was started. "
    "Please try again in a minute."
)
# For the uses line, which starts nothing (web/routes/account.py, uses_left).
USES_UNREACHABLE = try_again("check your remaining uses")
MY_LIMIT = "You've used your {allowed} {what} for this hour. The next one comes back in {wait}."
GUEST_LIMIT = (
    "Guests get {allowed} {what} an hour, and they're used up. Sign in for {per_account} an "
    "hour, or try again in {wait}."
)
GUESTS_HOURLY_LIMIT = (
    "Guests together get {allowed} {what} an hour, and they're used up. Sign in for your own "
    "{per_account} an hour."
)
GUESTS_DAILY_LIMIT = (
    "Guests together get {allowed} {what} a day, and they're used up. Sign in for your own "
    "{per_account} an hour."
)
EVERYONE_HOURLY_LIMIT = (
    "The app allows {allowed} {what} an hour for everyone together, and they're used up. "
    "Please try again later this hour."
)
EVERYONE_DAILY_LIMIT = (
    "The app allows {allowed} {what} a day for everyone together, and they're used up. "
    "Please try again tomorrow."
)
SEARCHING_PAUSED = (
    "New research is paused: FirmFinds has used this month's free web searches. It works "
    "again when the monthly allowance resets."
)

# ----- Practice interview (prep/practice.py, web/routes/practice.py) -----

ANSWER_TOO_SHORT = "Write a little more first: a sentence or two about a real example."
PRACTICE_FAILED = (
    "Couldn't review your answer right now: the AI may be busy. Your answer is still here; "
    "try again in a minute."
)

# ----- Saved prep sheets, settings and the account (web/routes/, web/server.py) -----

SIGN_IN_TO_SAVE = "Sign in to keep your prep sheets on any device."
PACK_NOT_FOUND = "That prep sheet isn't saved anymore. It may have been removed on another device."
CLAIM_GONE = "This prep sheet couldn't be saved to your account. Copy or download it to keep it."
PACKS_UNAVAILABLE = try_again("reach your saved prep sheets")
SETTINGS_UNAVAILABLE = try_again("reach your settings")
TYPE_TO_DELETE = 'To delete your account, type "{phrase}".'
DASHBOARD_UNAVAILABLE = try_again("load the dashboard")
NOT_FOUND = "Not found."

# ----- Requests the server can't take (web/app.py, web/pages.py) -----

UNREADABLE_REQUEST = "FirmFinds couldn't read that request. Please reload the page and try again."
FROM_ANOTHER_SITE = "This request came from another website, so it wasn't run."
TOO_LARGE = "That request is too large."
