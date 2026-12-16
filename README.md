# PyDicts Tutor – a small ontology-based tutoring system for Python dictionaries

COM7032M portfolio project. The tutor teaches the behaviour of Python dictionaries with
"what does this code print?" questions. All teaching content comes from an OWL
ontology that can be opened and edited in Protégé; a reasoner (HermiT) infers which exercises test which
misconception.

## Files

| Path | What it is |
|---|---|
| `ontology/pydicts.owl` | The OWL 2 ontology (open it in Protégé) |
| `app.py` | The whole application: domain model, student model (BKT), tutor and web pages |
| `templates/`, `static/` | 4 HTML pages and one stylesheet |
| `tests/test_app.py` | 19 automated tests |
| `docs/` | The report (`COM7032M_ITS_Report.docx`) and its figures |

## Run it

Needs Python 3.10+ and Java 11+ (Java is only for the HermiT reasoner; without it the
app still runs on the asserted facts).

```bash
pip install -r requirements.txt
python app.py
```

Open http://127.0.0.1:8090 and press **Start practice**.

Run the tests:

```bash
python -m pytest -q
```

## Deploy it

On an Ubuntu or Debian server, from the project folder:

```bash
sudo apt update && sudo apt install -y python3-venv default-jre-headless
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
export ITS_SECRET_KEY="$(openssl rand -hex 32)"
nohup .venv/bin/python app.py > app.log 2>&1 &
sleep 15; curl http://127.0.0.1:8090/health
```

To use another port, change `PORT` near the top of `app.py` and start the app again.

The last command should show `"reasoner":true`. Allow port 8090 in the server's firewall and in the
cloud provider's security settings, then open `http://SERVER-IP:8090/`.

With HTTPS, also run `export ITS_HTTPS_ONLY=1` before starting. Do not set it on a plain `http://`
address, because browsers would then refuse the cookie.

## How it works

1. **Domain model** – `pydicts.owl` holds 10 concepts with prerequisites, 51 exercises,
   their wrong options, 27 misconceptions, hints and explanations. At start-up HermiT runs
   and the SWRL rule infers `probesMisconception` for each exercise.
2. **Student model** – Bayesian Knowledge Tracing gives a mastery probability per concept;
   wrong answers that match a misconception make that misconception "active".
3. **Tutor** – the learner chooses the number of questions, which always go from easy to hard.
   At each level the tutor retests an active misconception with a *new* question the reasoner
   says probes it; otherwise it spreads the topics, preferring those whose prerequisites are
   mastered and where mastery is lowest. No question repeats within a practice, and each one says *why* it was chosen.
4. **Interface** – FastAPI + Jinja2: Practice, Question, Feedback, Results.

## Screenshots of Protégé for the report (Figures 2a and 2b)

1. Open Protégé 5.6 → *File › Open* → `ontology/pydicts.owl`.
2. *Reasoner › HermiT* → *Start reasoner*.
3. Figure 2a: *Entities › Classes* → `DiagnosticExercise`, showing its definition and the
   yellow inferred members.
4. Figure 2b: click *'Using get() #3'* in that list and show the yellow inferred
   `probesMisconception` rows under *Property assertions*.
5. Save with *File › Save* (keep the RDF/XML format), then run the tests again.
