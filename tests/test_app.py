"""Tests for PyDicts Tutor: ontology, reasoner, student model and web pages."""
import contextlib
import io
import re

from fastapi.testclient import TestClient

import app as its


def test_ontology_content_loaded():
    assert len(its.CONCEPTS) == 10
    assert len(its.EXERCISES) == 51
    assert len(list(its.onto.Misconception.instances())) == 27


def test_every_exercise_has_one_correct_and_two_wrong_options():
    for e in its.EXERCISES:
        texts = [t for t, _ in its.options(e)]
        assert e.correctAnswer in texts
        assert len(texts) == len(set(texts)) >= 3


def test_reasoner_infers_swrl_probes():
    assert its.REASONER_OK
    ex = its.onto.ex_Get_3
    expected = {d.indicatesMisconception.name for d in ex.hasDistractor if d.indicatesMisconception}
    assert expected and its.probes(ex) == expected


def test_first_concept_has_no_prerequisites():
    assert its.DIRECT_PREREQS[its.CONCEPTS[0].name] == []


def test_bkt_moves_mastery_in_the_right_direction():
    assert its.bkt_update(0.15, True) > 0.15
    assert its.bkt_update(0.5, False) < 0.5
    p = 0.15
    for _ in range(4):
        p = its.bkt_update(p, True)
    assert p >= its.MASTERED


def start(count=51):
    client = TestClient(its.app)
    client.post("/start", data={"count": count})
    return client


def answer(client, correct):
    """Answer the current question; a wrong answer uses a misconception option if there is one."""
    page = client.get("/question").text
    ex_id = re.search(r'name="exercise_id" value="([^"]+)"', page).group(1)
    e = its.onto[ex_id]
    wrong = sorted((o for o in its.options(e) if o[0] != e.correctAnswer), key=lambda o: o[1] is None)
    choice = e.correctAnswer if correct else wrong[0][0]
    # a real browser submits line breaks as CRLF
    return e, client.post("/answer", data={"exercise_id": ex_id, "choice": choice.replace("\n", "\r\n")})


def test_pages_render():
    client = start()
    assert "How many questions?" in client.get("/").text
    assert "Why this question?" in client.get("/question").text


def test_learner_chooses_number_of_questions():
    client = start(count=5)
    for n in range(1, 6):
        assert f"Question {n} of 5" in client.get("/question").text
        answer(client, True)
    page = client.get("/question")
    assert page.url.path == "/results" and "<b>5 of 5</b>" in page.text


def test_questions_go_from_easy_to_hard():
    assert its.difficulty_plan(3) == [1, 2, 3]
    assert its.difficulty_plan(10) == [1, 1, 1, 1, 2, 2, 2, 3, 3, 3]
    assert len(its.difficulty_plan(500)) == 51  # never more than the ontology holds
    client = start(count=10)
    levels = [answer(client, n % 2 == 0)[0].hasDifficulty for n in range(10)]
    assert levels == its.difficulty_plan(10)


def test_short_practice_covers_different_topics():
    client = start(count=3)
    assert len({answer(client, True)[0].assesses.name for _ in range(3)}) == 3


def test_second_practice_starts_with_unsolved_questions():
    client = start(count=3)
    first = {answer(client, True)[0].name for _ in range(3)}
    client.post("/start", data={"count": 3})
    assert not first & {answer(client, True)[0].name for _ in range(3)}


def test_wrong_answers_always_move_ahead_to_a_new_question():
    client = start(count=51)
    asked = [answer(client, False)[0].name for _ in range(51)]
    assert len(set(asked)) == 51  # all wrong, yet never the same question twice


def test_wrong_answer_is_diagnosed_then_retested_and_fixed():
    client = start(count=3)
    first, r = answer(client, False)
    assert "Diagnosis: len() counts keys and values" in r.text
    assert "showed the misconception" in client.get("/question").text
    second, r = answer(client, True)
    assert second != first and "Misconception fixed" in r.text
    page = client.get("/results").text
    assert "Misconceptions you fixed" in page and "Revise <b>Creating dictionaries</b>" in page


def test_invalid_or_repeated_answers_are_rejected():
    client = start()
    bad = client.post("/answer", data={"exercise_id": "nope", "choice": "x"}, follow_redirects=False)
    assert bad.status_code == 303
    e, _ = answer(client, True)
    again = client.post("/answer", data={"exercise_id": e.name, "choice": e.correctAnswer}, follow_redirects=False)
    assert again.status_code == 303


def test_results_need_a_practice_first():
    assert TestClient(its.app).get("/results").url.path == "/"


def test_every_stored_answer_matches_real_python():
    for e in its.EXERCISES:
        out = io.StringIO()
        try:
            with contextlib.redirect_stdout(out):
                exec(e.codeSnippet, {})
            printed = out.getvalue()
        except Exception as error:
            printed = out.getvalue() + f"Error: {type(error).__name__}"
        assert printed.strip() == e.correctAnswer.strip(), e.name


def test_progress_always_fits_in_a_browser_cookie():
    client = start(count=51)
    largest = 0
    for right in (lambda n: True, lambda n: False, lambda n: n % 2):  # three full practices
        client.post("/start", data={"count": 51})
        for n in range(51):
            answer(client, right(n))
            largest = max(largest, len(client.cookies["session"]))
    assert largest < 3900  # browsers drop cookies over about 4096 bytes


def test_every_misconception_can_be_tested_again():
    for m in its.onto.Misconception.instances():
        assert sum(m.name in its.probes(e) for e in its.EXERCISES) >= 2, m.name


def test_reasoner_infers_valid_key_types():
    assert {t.name for t in its.onto.ValidKeyType.instances()} == {"PyStr", "PyInt"}


def test_security_settings_for_deployment():
    client = start()
    page = client.get("/")
    assert "default-src 'none'" in page.headers["content-security-policy"]
    assert page.headers["x-frame-options"] == "DENY"
    assert client.get("/docs").status_code == 404  # no public API pages
    cookie = client.post("/start", data={"count": 3}, follow_redirects=False).headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=lax" in cookie
    assert client.get("/health").json() == {"status": "ok", "reasoner": True, "questions": 51}
