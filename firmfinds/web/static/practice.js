// Practice interview (2026-11-19): "Why do you want to work here?", then the sheet's
// "Questions they may ask you", one at a time. After each answer, a practice score from 1
// to 5 and what the answer shows or misses, quoting the person's own words
// (prep/practice.py), then one follow-up question. An answer can be typed or spoken.
// Answers stay in this page only: nothing is saved.

const practiceDialog = $("#practice-dialog");
const practiceBody = $("#practice-body");
const MIN_PRACTICE_WORDS = 8;
// The most an answer holds, as the server allows (prep/practice.py). A follow-up also
// carries its question and the first answer (web/app.py, PracticeAnswer.earlier).
const MAX_ANSWER_CHARS = 3000;
const MAX_EARLIER_CHARS = MAX_ANSWER_CHARS + 500;
// How long an answer takes to say, at a typical speaking pace, and what's a good length:
// most interview answers run 1 to 2 minutes (2026-11-19).
const WORDS_PER_MINUTE = 140;
// An English word with its space is about 6 characters. Counting letters too, the guide
// moves with every key, and text without spaces isn't taken for one short word (the owner saw
// "About 1 s" stay put, 2026-11-19).
const CHARACTERS_PER_WORD = 6;
// Shown to the nearest 10 seconds: speaking pace varies so much (about 110 to 290 words a
// minute in recorded conversations) that seconds would claim a precision the estimate
// lacks, and a number changing with every key pulls attention from the answer (the owner chose
// 10 s after the research, 2026-11-19).
const TIME_STEP_SECONDS = 10;
const LENGTHS = [
  { upTo: 45, tone: "short", say: "a bit short: add how it turned out" },
  { upTo: 120, tone: "good", say: "a good length" },
  { upTo: 180, tone: "long", say: "getting long: aim for under 2 minutes" },
  { upTo: Infinity, tone: "too-long", say: "too long: most answers are 1 to 2 minutes" },
];
const TIPS = {
  why: "Name something specific to this company, why it matters to you, and what you'd bring.",
  behavioral: "Answer with a real example: the situation, what you did, how it turned out.",
};
const SCORE_WORDS = {
  1: "Not there yet",
  2: "A start",
  3: "Solid, with one part missing",
  4: "Strong",
  5: "Complete",
};
// The browser's own speech-to-text, where it has one (Chrome, Edge, Safari; not Firefox).
const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
// Material Design "mic" icon (Apache License 2.0), as the menu's icons.
const MIC_PATH =
  "M12 14c1.66 0 3-1.34 3-3V5c0-1.66-1.34-3-3-3S9 3.34 9 5v6c0 1.66 1.34 3 3 3zm5.3-3c0 " +
  "3-2.54 5.1-5.3 5.1S6.7 14 6.7 11H5c0 3.41 2.72 6.23 6 6.72V21h2v-3.28c3.28-.48 6-3.3 " +
  "6-6.72h-1.7z";

let practice = null; // { pack, items, index, answers, results }
let listening = null; // the speech recognition in use, if any
let practiceScreen = 0; // counts the screens shown, so a late review knows it's too late

// Every screen of the practice is shown this way.
function showPracticeScreen(...nodes) {
  practiceScreen += 1;
  practiceBody.replaceChildren(...nodes);
}

function practiceItems(pack) {
  const questions = (pack.practice?.questions || []).map((text) => ({ text, kind: "behavioral" }));
  if (pack.practice?.company_facts?.length && pack.company) {
    questions.unshift({ text: `Why do you want to work at ${pack.company}?`, kind: "why" });
  }
  return questions;
}

// A sheet built before 2026-11-19, or one with no questions, has no practice.
function addPracticeButton(body, pack) {
  const items = practiceItems(pack);
  if (!pack.practice?.questions?.length) return;
  const heading = [...body.querySelectorAll(":scope > h2")].find(
    (h2) => h2.textContent.trim() === "Questions they may ask you",
  );
  if (!heading) return;
  const row = element("p", "practice-start");
  const button = element("button", "primary", "Practice interview");
  button.type = "button";
  button.addEventListener("click", () => startPractice(pack));
  row.append(button, element("span", "hint", practiceLength(pack, items)));
  heading.after(row);
}

// What the practice covers, and about how long it takes: "“Why Acme?” and these 3
// questions, about 10 minutes". It asks why this company first, which the list doesn't
// show, so "4 questions" over a list of 3 read as one missing (2026-11-20). About 2½
// minutes a question, the answer and its feedback together.
const MINUTES_PER_QUESTION = 2.5;

function practiceLength(pack, items) {
  const listed = pack.practice.questions.length;
  const minutes = Math.max(5, Math.round((items.length * MINUTES_PER_QUESTION) / 5) * 5);
  const these = listed === 1 ? "this question" : `these ${listed} questions`;
  const asked = items.length > listed ? `“Why ${pack.company}?” and ${these}` : these;
  return `${asked[0].toUpperCase()}${asked.slice(1)}, about ${minutes} minutes`;
}

function startPractice(pack) {
  practice = { pack, items: practiceItems(pack), index: 0, answers: [], results: [] };
  showPracticeQuestion();
  if (!practiceDialog.open) practiceDialog.showModal();
}

function practiceCounter() {
  return element(
    "p",
    "practice-count",
    `Question ${practice.index + 1} of ${practice.items.length}`,
  );
}

function micIcon() {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  svg.setAttribute("class", "button-icon");
  const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
  path.setAttribute("d", MIC_PATH);
  svg.append(path);
  return svg;
}

function stopListening() {
  if (listening) listening.stop();
  listening = null;
}

// "Speak": what's said is added to the box as it's heard, ready to edit before sending.
function speakButton(box, problem) {
  const button = element("button", "speak-button");
  button.type = "button";
  button.setAttribute("aria-pressed", "false");
  const label = element("span", "", "Speak");
  button.append(micIcon(), label);
  const status = element("span", "hint speak-status");
  status.setAttribute("role", "status");

  const show = (on) => {
    button.setAttribute("aria-pressed", String(on));
    label.textContent = on ? "Stop" : "Speak";
    status.textContent = on ? "Listening… speak your answer." : "";
  };
  button.addEventListener("click", () => {
    if (listening) {
      stopListening();
      show(false);
      return;
    }
    const heard = new Recognition();
    heard.lang = document.documentElement.lang || "en-US";
    heard.continuous = true;
    heard.interimResults = true;
    const before = box.value.trim();
    heard.onresult = (event) => {
      const words = [...event.results].map((result) => result[0].transcript).join(" ");
      // Typing stops at the box's limit, but text set by script doesn't: a long spoken
      // answer went over it, and the server refused it (audit, 2026-11-20).
      box.value = [before, words.trim()].filter(Boolean).join(" ").slice(0, MAX_ANSWER_CHARS);
      box.dispatchEvent(new Event("input")); // the length guide follows spoken words too
    };
    heard.onerror = (event) => {
      problem.textContent =
        event.error === "not-allowed" || event.error === "service-not-allowed"
          ? "The microphone is blocked. Allow it from your browser's address bar, or type your answer."
          : "Couldn't hear that. Try again, or type your answer.";
      problem.hidden = false;
    };
    heard.onend = () => {
      if (listening === heard) listening = null;
      show(false);
    };
    problem.hidden = true;
    listening = heard;
    heard.start();
    show(true);
  });
  return [button, status];
}

function answerBox(id, label, problem, draft = "") {
  const field = element("div", "practice-field");
  const labelNode = element("label", "", label);
  labelNode.htmlFor = id;
  const box = element("textarea");
  box.id = id;
  box.rows = 7;
  box.maxLength = MAX_ANSWER_CHARS;
  box.value = draft;
  field.append(labelNode, box, lengthGuide(box));
  if (Recognition) {
    const row = element("div", "speak-row");
    row.append(...speakButton(box, problem));
    field.append(row);
  }
  return { field, box };
}

function spokenTime(seconds) {
  const minutes = Math.floor(seconds / 60);
  const rest = Math.round(seconds % 60);
  if (!minutes) return `${rest} s`;
  return rest ? `${minutes} min ${rest} s` : `${minutes} min`;
}

// "About 1 min 10 s when spoken · a good length", updated as the answer grows. Only a
// change of verdict is announced to a screen reader, not every word.
function lengthGuide(box) {
  const guide = element("p", "length-guide");
  const time = element("span");
  const verdict = element("span");
  verdict.setAttribute("role", "status");
  guide.append(time, document.createTextNode(" · "), verdict);
  const update = () => {
    const text = box.value.trim();
    const counted = text.split(/\s+/).filter(Boolean).length;
    const words = Math.max(counted, text.length / CHARACTERS_PER_WORD);
    guide.hidden = !text;
    const exact = (words / WORDS_PER_MINUTE) * 60;
    const step = TIME_STEP_SECONDS;
    const seconds = Math.max(step, Math.round(exact / step) * step);
    const length = LENGTHS.find((limit) => seconds < limit.upTo);
    time.textContent = `About ${spokenTime(seconds)} when spoken`;
    guide.dataset.tone = length.tone;
    if (verdict.textContent !== length.say) verdict.textContent = length.say;
  };
  box.addEventListener("input", update);
  update();
  return guide;
}

function practiceProblem() {
  const problem = element("p", "form-error");
  problem.setAttribute("role", "alert");
  problem.hidden = true;
  return problem;
}

function showPracticeQuestion(draft = practice.answers[practice.index] || "") {
  stopListening();
  const item = practice.items[practice.index];
  const problem = practiceProblem();
  const { field, box } = answerBox("practice-answer", "Your answer", problem, draft);
  const skip = element("button", "", "Skip");
  skip.type = "button";
  skip.addEventListener("click", () => nextPracticeQuestion());
  const submit = element("button", "primary", "Submit answer");
  submit.type = "submit";
  const form = element("form", "practice-form");
  const actions = element("div", "confirm-actions");
  actions.append(skip, submit);
  form.append(field, problem, actions);
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    submitPracticeAnswer({ item, answer: box.value, problem, button: submit });
  });
  showPracticeScreen(
    practiceCounter(),
    element("p", "practice-question", item.text),
    element("p", "hint", TIPS[item.kind]),
    form,
  );
  box.focus();
}

async function submitPracticeAnswer({ item, answer, problem, button, earlier = "" }) {
  stopListening();
  if (answer.trim().split(/\s+/).filter(Boolean).length < MIN_PRACTICE_WORDS) {
    problem.textContent = "Write a little more first: a sentence or two about a real example.";
    problem.hidden = false;
    return;
  }
  if (!earlier) practice.answers[practice.index] = answer;
  problem.hidden = true;
  button.disabled = true;
  const label = button.textContent;
  button.textContent = "Reviewing…";
  // Skip, Try again, or closing and starting over moves on while the review is asked for:
  // a review for a screen no longer showing is dropped. It used to cover the next screen,
  // which then read "Question 3 of 2" (debug round, 2026-11-21).
  const screen = practiceScreen;
  try {
    const { pack } = practice;
    const feedback = await requestJson("/api/practice", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        company: pack.company || "",
        role: pack.role || "",
        question: item.text,
        answer: answer.slice(0, MAX_ANSWER_CHARS),
        posting_lines: pack.practice.posting_lines || [],
        values: pack.practice.values || [],
        company_facts: pack.practice.company_facts || [],
        kind: item.kind,
        earlier: earlier.slice(0, MAX_EARLIER_CHARS),
      }),
    });
    if (screen !== practiceScreen) return; // moved on meanwhile
    if (!earlier) practice.results[practice.index] = { question: item.text, ...feedback };
    showPracticeFeedback(feedback, { item, answer, isFollowUp: Boolean(earlier) });
  } catch (error) {
    if (screen !== practiceScreen) return;
    problem.textContent = error.message;
    problem.hidden = false;
    button.disabled = false;
    button.textContent = label;
  }
}

function feedbackList(feedback) {
  const list = element("ul", "practice-parts");
  for (const part of feedback.parts) {
    const item = element("li", part.shown ? "shown" : "missing");
    item.append(
      element("span", "practice-mark", part.shown ? "✓" : "✗"),
      element("strong", "", `${part.label}: `),
      document.createTextNode(part.note),
    );
    if (part.quote) item.append(element("q", "practice-quote", part.quote));
    list.append(item);
  }
  return list;
}

function showPracticeFeedback(feedback, { item, answer, isFollowUp }) {
  const score = element("p", "practice-score");
  score.tabIndex = -1; // focused, so a screen reader reads the score first
  score.append(
    element("strong", "", `Practice score: ${feedback.score} / 5`),
    document.createTextNode(` · ${SCORE_WORDS[feedback.score] || ""}`),
  );
  const parts = [isFollowUp ? element("p", "practice-count", "Your follow-up answer") : null];
  parts.push(score, feedbackList(feedback));
  if (feedback.fact_to_use) {
    parts.push(element("p", "practice-add", `A fact you could use: ${feedback.fact_to_use}`));
  }
  if (feedback.add) parts.push(element("p", "practice-add", `Try adding: ${feedback.add}`));
  parts.push(
    element("p", "hint", "A practice score is the AI's reading of your answer, not a prediction."),
  );
  if (feedback.follow_up && !isFollowUp) {
    parts.push(followUpForm(feedback.follow_up, item, answer));
  }
  const again = element("button", "", "Try again");
  again.type = "button";
  again.addEventListener("click", () => showPracticeQuestion(practice.answers[practice.index]));
  const last = practice.index + 1 >= practice.items.length;
  const next = element("button", "primary", last ? "See summary" : "Next question");
  next.type = "button";
  next.addEventListener("click", () => nextPracticeQuestion());
  const actions = element("div", "confirm-actions");
  if (isFollowUp) actions.append(next);
  else actions.append(again, next);
  parts.push(actions);
  showPracticeScreen(practiceCounter(), ...parts.filter(Boolean));
  practiceBody.scrollTop = 0;
  score.focus();
}

function followUpForm(followUp, item, answer) {
  const form = element("form", "practice-form practice-follow-up");
  const problem = practiceProblem();
  const { field, box } = answerBox("practice-follow-up", "Answer the follow-up", problem);
  const submit = element("button", "primary", "Answer follow-up");
  submit.type = "submit";
  const actions = element("div", "confirm-actions");
  actions.append(submit);
  form.append(element("p", "practice-question", `Follow-up: ${followUp}`), field, problem, actions);
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    submitPracticeAnswer({
      item: { text: followUp, kind: "behavioral" },
      answer: box.value,
      problem,
      button: submit,
      earlier: `${item.text} Their answer: ${answer}`,
    });
  });
  return form;
}

function nextPracticeQuestion() {
  practice.index += 1;
  if (practice.index < practice.items.length) showPracticeQuestion();
  else showPracticeSummary();
}

function showPracticeSummary() {
  stopListening();
  const answered = practice.results.filter(Boolean);
  const parts = [];
  if (!answered.length) {
    parts.push(element("p", "", "No answers this time. Practice again whenever you're ready."));
  } else {
    const average = answered.reduce((sum, result) => sum + result.score, 0) / answered.length;
    const best = answered.reduce((top, result) => (result.score > top.score ? result : top));
    const missed = {};
    for (const result of answered) {
      for (const part of result.parts)
        if (!part.shown) missed[part.label] = (missed[part.label] || 0) + 1;
    }
    const [weakest, count] = Object.entries(missed).sort((a, b) => b[1] - a[1])[0] || [];
    const answers = `${answered.length} answer${answered.length === 1 ? "" : "s"}`;
    parts.push(
      element(
        "p",
        "practice-score",
        `Average practice score: ${average.toFixed(1)} / 5 over ${answers}`,
      ),
      element("p", "", `Strongest: “${best.question}” (${best.score} / 5)`),
    );
    if (weakest) {
      parts.push(
        element(
          "p",
          "",
          `Work on: ${weakest.toLowerCase()}, missing in ${count} of ${answered.length}.`,
        ),
      );
    }
  }
  const again = element("button", "", "Practice again");
  again.type = "button";
  again.addEventListener("click", () => startPractice(practice.pack));
  const done = element("button", "primary", "Back to my sheet");
  done.type = "button";
  done.addEventListener("click", () => practiceDialog.close());
  const actions = element("div", "confirm-actions");
  actions.append(again, done);
  showPracticeScreen(element("p", "practice-count", "Summary"), ...parts, actions);
  done.focus();
}

$("#practice-close").addEventListener("click", () => practiceDialog.close());
practiceDialog.addEventListener("close", () => stopListening());
