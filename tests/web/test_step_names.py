"""Every step a prep sheet runs is one the step table names (core/steps.py), so each gets
the AI models and the progress line meant for it. Step names were typed where each step ran
and matched as text elsewhere: renaming the writer's step would have moved it to the fast
models, with every test still passing."""

from firmfinds.ai.lumen import job_of
from firmfinds.core.steps import (
    CHECK_TALK,
    FACT_CHECK,
    PRACTICE_FEEDBACK,
    TALKING_POINTS,
    WRITE_BRIEF,
    step_named,
)
from tests.fakes import FakeLLM, run_slot_freed
from tests.web.test_app import make_client
from tests.web.test_prep import build, pack_of, pasted


class RecordingLLM(FakeLLM):
    """The fake AI, noting the name of each step that asks it."""

    def __init__(self, **options):
        super().__init__(**options)
        self.asked: list[str] = []

    def structured(self, schema, system, user, step):
        self.asked.append(step.name)
        return super().structured(schema, system, user, step)

    def run_agent(self, system, user, tools, finish, step, max_tool_calls):
        self.asked.append(step.name)
        return super().run_agent(system, user, tools, finish, step, max_tool_calls)


def test_every_step_of_a_sheet_is_named_and_asks_the_models_meant_for_it(tmp_path):
    llm = RecordingLLM(website_options={"Acme": [("Acme", "https://acme.example")]})
    app, client = make_client(tmp_path, llm=llm)
    logs = []  # every run's log, as the app makes it
    make_services = app.state.server.make_services
    app.state.server.make_services = lambda label, budget, log: make_services(
        label, budget, logs.append(log) or log
    )

    read = pasted(client)
    assert client.get("/api/website", params={"company": "Acme"}).status_code == 200
    assert pack_of(build(client, read["token"]))
    practice = {
        "company": "Acme",
        "role": "Data Analyst Intern",
        "question": "Tell me about a time you used data to make a decision.",
        "answer": "In my statistics class project I cleaned survey data and found a trend.",
    }
    assert client.post("/api/practice", json=practice).status_code == 200
    assert run_slot_freed(app)  # every run is over

    logged = [step.name for log in logs for step in log.steps]
    assert logged and llm.asked
    assert [name for name in [*logged, *llm.asked] if step_named(name) is None] == []
    by_job = {
        job: {name for name in llm.asked if job_of(name) == job} for job in ("careful", "check")
    }
    assert by_job["careful"] == {WRITE_BRIEF.name, TALKING_POINTS.name, PRACTICE_FEEDBACK.name}
    assert by_job["check"] == {FACT_CHECK.name, CHECK_TALK.name}
