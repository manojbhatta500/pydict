"""PyDicts Tutor: a small ontology-driven tutoring system for Python dictionaries.

Run:  python app.py   then open http://127.0.0.1:8090

How it works
  * Domain model  - every concept, exercise, hint and misconception is read from
    ontology/pydicts.owl (edit it in Protege). HermiT runs at start-up so the
    SWRL rule can infer which misconception each exercise probes.
  * Student model - Bayesian Knowledge Tracing: one mastery probability per concept,
    plus the learner's active misconceptions (kept in a signed session cookie).
  * Tutor model   - the learner picks the number of questions, which go from easy to hard.
    At each level the tutor 1) retests an active misconception with a new question, else
    2) spreads the topics, preferring ready (prerequisites mastered) and weak ones.
  * Interface     - FastAPI + Jinja2 pages: practice, question, feedback, results.
"""
import os
import secrets
from pathlib import Path

import uvicorn
from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from owlready2 import World, sync_reasoner_hermit
from starlette.middleware.sessions import SessionMiddleware

# ------------------------------------------------------------ server settings
HOST = "0.0.0.0"  # accept visitors from other computers; "127.0.0.1" = this computer only
PORT = 8090       # change this number if the port is already in use

BASE = Path(__file__).parent
ONTOLOGY = Path(os.environ.get("ITS_ONTOLOGY", BASE / "ontology" / "pydicts.owl"))

# --------------------------------------------------------------- domain model
world = World()
onto = world.get_ontology(ONTOLOGY.resolve().as_uri()).load()
# the reasoner makes requiresPrerequisite transitive, so keep the direct links first
DIRECT_PREREQS = {c.name: [p.name for p in c.requiresPrerequisite] for c in onto.Concept.instances()}
try:
    with onto:
        sync_reasoner_hermit(world, infer_property_values=True, debug=0)
    REASONER_OK = True
except Exception:  # no Java: run without inferences
    REASONER_OK = False


def label(x):
    return str(x.label[0]) if x.label else x.name


CONCEPTS = sorted(onto.Concept.instances(), key=lambda c: c.sequenceOrder or 99)
EXERCISES = list(onto.Exercise.instances())


def probes(ex):
    """Misconceptions an exercise can detect (inferred by the SWRL rule)."""
    if REASONER_OK:
        return {m.name for m in ex.probesMisconception}
    return {d.indicatesMisconception.name for d in ex.hasDistractor if d.indicatesMisconception}


# -------------------------------------------------------------- student model
LEVELS = {1: "easy", 2: "medium", 3: "hard"}  # hasDifficulty in the ontology
P_INIT, P_LEARN, P_SLIP, P_GUESS, MASTERED = 0.15, 0.20, 0.10, 1 / 3, 0.90


def bkt_update(p, correct):
    """Bayesian Knowledge Tracing (Corbett and Anderson, 1994)."""
    if correct:
        post = p * (1 - P_SLIP) / (p * (1 - P_SLIP) + (1 - p) * P_GUESS)
    else:
        post = p * P_SLIP / (p * P_SLIP + (1 - p) * (1 - P_GUESS))
    return post + (1 - post) * P_LEARN


def state(request):
    s = request.session
    s.setdefault("mastery", {})         # concept name -> probability (kept between practices)
    s.setdefault("misconceptions", [])  # misconceptions still to fix
    s.setdefault("solved", [])          # exercises answered correctly at least once
    # ignore anything in an old cookie that is no longer in the ontology
    s["misconceptions"] = [m for m in s["misconceptions"] if onto[m] is not None]
    if "plan" not in s.get("practice", {}):
        s.pop("practice", None)
    return s


def mastery(s, concept):
    return s["mastery"].get(concept.name, P_INIT)


def unlocked(s, concept):
    return all(s["mastery"].get(p, P_INIT) >= MASTERED for p in DIRECT_PREREQS[concept.name])


# --------------------------------------------------------------- tutor model
def difficulty_plan(count):
    """Difficulty of each question, easy to hard, e.g. 3 -> [1, 2, 3]; as even as the ontology allows."""
    left = {level: sum(e.hasDifficulty == level for e in EXERCISES) for level in LEVELS}
    plan = []
    while len(plan) < min(count, len(EXERCISES)):
        for level in LEVELS:
            if left[level] and len(plan) < count:
                left[level] -= 1
                plan.append(level)
    return sorted(plan)


def next_exercise(s):
    """Return (exercise, reason) for the current practice, or (None, "") when it is over.

    Questions go from easy to hard and never repeat, so the learner always moves ahead.
    """
    practice = s.get("practice")
    if not practice or len(practice["asked"]) >= len(practice["plan"]):
        return None, ""
    level = practice["plan"][len(practice["asked"])]
    new = [e for e in EXERCISES if e.hasDifficulty == level and e.name not in practice["asked"]]

    def times_asked(c):
        return practice["score"].get(c.name, [0, 0])[1]

    def priority(e):
        c = e.assesses
        return (e.name in s["solved"],   # questions not answered correctly before
                times_asked(c),          # then a spread of topics
                not unlocked(s, c),      # then topics whose prerequisites are mastered
                mastery(s, c),           # then the weakest topic
                c.sequenceOrder, e.name)

    # 1. remediation: a question at this level that probes one of the learner's misconceptions
    for m in s["misconceptions"]:
        found = [e for e in new if m in probes(e)]
        if found:
            how = "The reasoner found that this question" if REASONER_OK else "This question"
            return min(found, key=priority), (
                f"An earlier answer showed the misconception “{label(onto[m])}”. "
                f"{how} tests the same idea, so a correct answer will fix it.")
    # 2. otherwise the most useful question at this level
    e = min(new, key=priority)
    c = e.assesses
    if times_asked(c):
        why = f"It returns to “{label(c)}”, where your mastery is {mastery(s, c):.0%}."
    else:
        why = f"“{label(c)}” has not come up yet in this practice."
    return e, f"Questions go from easy to hard and this one is {LEVELS[level]}. {why}"


def options(e):
    opts = [(e.correctAnswer, None)] + [(d.optionText, d.indicatesMisconception) for d in e.hasDistractor]
    return sorted(opts, key=lambda o: o[0])  # fixed order that does not reveal the answer


# ----------------------------------------------------------------- interface
app = FastAPI(title="PyDicts Tutor", docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(
    SessionMiddleware,
    secret_key=os.environ.get("ITS_SECRET_KEY") or secrets.token_hex(32),  # random if not set
    https_only=os.environ.get("ITS_HTTPS_ONLY") == "1",  # set to 1 when the site uses HTTPS
)
app.mount("/static", StaticFiles(directory=BASE / "static"), name="static")
templates = Jinja2Templates(directory=BASE / "templates")


@app.middleware("http")
async def security_headers(request: Request, call_next):
    """Standard browser protections: own content only, no framing, no type guessing."""
    response = await call_next(request)
    response.headers["Content-Security-Policy"] = (
        "default-src 'none'; style-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'")
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


@app.get("/health")
def health():
    """For the hosting server: is the app up, and did the reasoner run?"""
    return {"status": "ok", "reasoner": REASONER_OK, "questions": len(EXERCISES)}


@app.get("/", response_class=HTMLResponse)
def home(request: Request):
    s = state(request)
    rows = [{"label": label(c), "p": mastery(s, c),
             "prereqs": [label(onto[p]) for p in DIRECT_PREREQS[c.name]]} for c in CONCEPTS]
    return templates.TemplateResponse(request, "index.html", {
        "rows": rows, "mastered": MASTERED, "reasoner_ok": REASONER_OK, "all": len(EXERCISES),
        "practice": s.get("practice"), "unfinished": next_exercise(s)[0] is not None,
        "misconceptions": [label(onto[m]) for m in s["misconceptions"]]})


@app.post("/start")
def start(request: Request, count: int = Form(10)):
    """Begin a new practice with the number of questions the learner chose."""
    s = state(request)
    s["practice"] = {"plan": difficulty_plan(max(1, count)), "asked": [], "score": {}, "fixed": []}
    return RedirectResponse("/question", status_code=303)


@app.get("/question", response_class=HTMLResponse)
def question(request: Request):
    s = state(request)
    e, reason = next_exercise(s)
    if e is None:  # practice finished (or not started)
        return RedirectResponse("/results", status_code=303)
    return templates.TemplateResponse(request, "question.html", {
        "e": e, "label": label(e.assesses), "reason": reason, "options": options(e),
        "number": len(s["practice"]["asked"]) + 1, "count": len(s["practice"]["plan"]), "level": LEVELS[e.hasDifficulty],
        "hints": [h.hintText for h in sorted(e.assesses.hasHint, key=lambda h: h.hintLevel or 0)]})


@app.post("/answer", response_class=HTMLResponse)
def answer(request: Request, exercise_id: str = Form(...), choice: str = Form(...)):
    s = state(request)
    choice = choice.replace("\r\n", "\n")  # browsers send line breaks in form values as CRLF
    e, _ = next_exercise(s)
    chosen = next((o for o in options(e) if o[0] == choice), None) if e else None
    if chosen is None or e.name != exercise_id:  # not the question that was asked
        return RedirectResponse("/question", status_code=303)
    correct = choice == e.correctAnswer
    c = e.assesses
    before = mastery(s, c)
    after = bkt_update(before, correct)
    s["mastery"] = {**s["mastery"], c.name: round(after, 4)}
    misconception, fixed = chosen[1], []
    if correct:
        if e.name not in s["solved"]:
            s["solved"] = s["solved"] + [e.name]
        fixed = [m for m in s["misconceptions"] if m in probes(e)]
        s["misconceptions"] = [m for m in s["misconceptions"] if m not in fixed]
    elif misconception is not None and misconception.name not in s["misconceptions"]:
        s["misconceptions"] = s["misconceptions"] + [misconception.name]
    practice = s["practice"]
    right, total = practice["score"].get(c.name, [0, 0])
    s["practice"] = {**practice, "asked": practice["asked"] + [e.name],
                     "score": {**practice["score"], c.name: [right + correct, total + 1]},
                     "fixed": practice["fixed"] + [m for m in fixed if m not in practice["fixed"]]}
    following, _ = next_exercise(s)
    return templates.TemplateResponse(request, "feedback.html", {
        "e": e, "label": label(c), "concept": c, "correct": correct, "choice": choice,
        "before": before, "after": after, "misconception": misconception,
        "number": len(practice["asked"]) + 1, "count": len(practice["plan"]), "last": following is None,
        "retest": bool(misconception and following and misconception.name in probes(following)),
        "fixed": [label(onto[m]) for m in fixed], "label_of": label})


@app.get("/results", response_class=HTMLResponse)
def results(request: Request):
    """Final feedback: score per topic, misconceptions fixed and what to revise."""
    s = state(request)
    practice = s.get("practice")
    if not practice or not practice["asked"]:
        return RedirectResponse("/", status_code=303)
    rows = []
    for c in CONCEPTS:
        if c.name in practice["score"]:
            right, total = practice["score"][c.name]
            rows.append({"concept": c, "label": label(c), "right": right, "total": total,
                         "percent": round(100 * right / total)})
    lowest = min(r["percent"] for r in rows)
    return templates.TemplateResponse(request, "results.html", {
        "rows": rows, "right": sum(r["right"] for r in rows), "total": sum(r["total"] for r in rows),
        "revise": [r for r in rows if r["percent"] == lowest] if lowest < 100 else [],
        "fixed": [onto[m] for m in practice["fixed"] if onto[m] is not None],
        "open": [onto[m] for m in s["misconceptions"]], "label_of": label})


@app.post("/reset")
def reset(request: Request):
    request.session.clear()
    return RedirectResponse("/", status_code=303)


if __name__ == "__main__":
    uvicorn.run(app, host=HOST, port=PORT)
