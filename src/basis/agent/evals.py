"""Phase 7: ask the assistant 30 questions with known answers, and score it.

Run with: python -m basis.agent.evals --name before

Each run has its own folder in data/agent/evals/. It holds a copy of the gold
tables, so new data cannot change the questions halfway, and its own cache and
log. The log is also the memory: a run that stops early carries on where it was
when the same command is used again.
"""

import argparse
import json
import shutil
import statistics
import sys
import time
from pathlib import Path

from basis import config, transforms
from basis.agent import assistant, eval_questions, eval_scoring, tools
from basis.agent.client import LlmClient

EVALS_DIR = config.AGENT_DIR / "evals"
METRICS = config.PROJECT_ROOT / "METRICS.md"
SAVED_ANSWERS = config.PROJECT_ROOT / "dashboard" / "saved_answers.json"
TABLES = (*tools.SQL_TABLES, *tools.FORECAST_TABLES)

# The free plan limits requests per minute, and most questions take two or three.
PAUSE_SECONDS = 5
# This many failures in a row mean that a limit is used up or the provider is down.
MAX_FAILURES = 3


def copy_gold(source, folder):
    """Copy the gold tables into the run's folder once, and return them."""
    target = folder / "gold"
    if not target.is_dir():
        tables = transforms.load(source, TABLES)
        newest = tables["storage_weekly"]["period_end"].max()
        if tables["forecast_next"]["period_end"].iloc[0] <= newest:
            raise RuntimeError("The saved forecast is old. Run python -m basis.forecast first")
        partial = folder / "gold.partial"
        partial.mkdir(parents=True, exist_ok=True)
        for name in TABLES:
            shutil.copy(source / f"{name}.parquet", partial)
        partial.rename(target)
    return transforms.load(target, TABLES)


def read_log(folder):
    path = folder / "requests.jsonl"
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text("utf-8").splitlines()]


def finished_answers(log):
    """Return the first finished answer to each question.

    Only a question the provider never answered is asked again. A wrong or
    withheld answer counts, so running twice cannot improve the score.
    """
    answers = {}
    for entry in log:
        if entry["status"] != assistant.FAILED:
            answers.setdefault(entry["question"], entry)
    return answers


def check_same_assistant(folder, version):
    """Refuse to mix two versions of the assistant in one run."""
    path = folder / "version.txt"
    if not path.is_file():
        path.write_text(version, encoding="utf-8")
    elif path.read_text("utf-8") != version:
        raise RuntimeError(
            f"The assistant's instructions, tools or models changed since the run "
            f"'{folder.name}' started. Use another --name"
        )


def ask_all(basis, questions, folder, sleep=time.sleep):
    """Ask what is not finished yet. Return True when nothing is left.

    The reworded questions come last, because they test whether an answer that
    is already saved gets reused.
    """
    originals = [question.text for question in questions]
    reworded = [question.reworded for question in questions if question.reworded]
    total = len(originals) + len(reworded)
    done = finished_answers(read_log(folder))
    for texts in (originals, reworded):
        failures = 0
        for text in texts:
            if text in done:
                continue
            print(f"\n[{len(done) + 1} of {total}] {text}", flush=True)
            answer = basis.ask(text)
            if answer.text == assistant.STOPPED:
                return False
            if answer.status == assistant.FAILED:
                print(f"  No answer: {answer.text}")
                failures += 1
                if failures == MAX_FAILURES:
                    print(f"\nStopping, because {MAX_FAILURES} questions in a row had no answer.")
                    return False
            else:
                failures = 0
                done[text] = answer
                source = "saved answer" if answer.cache_hit else answer.model
                print(f"  {answer.status} by {source} in {answer.seconds:.0f} seconds")
            sleep(PAUSE_SECONDS)
        if any(text not in done for text in texts):
            return False
    return True


# Scorecard


def _share(values):
    values = [value for value in values if value is not None]
    return f"{sum(values)} of {len(values)}"


def _average_cost(answers):
    costs = [answer["paid_plan_cost"] for answer in answers]
    return "not known" if None in costs else f"${statistics.mean(costs):.5f}"


def _answered_by(answer):
    took_over = any(note.startswith(assistant.TOOK_OVER) for note in answer["notes"])
    return f"{answer['model']}{', taking over' if took_over else ''}"


def scorecard(questions, log):
    """Return the scorecard as Markdown. Every question must be finished."""
    answers = finished_answers(log)
    pairs = [(question, answers[question.text]) for question in questions]
    scores = [eval_scoring.score(q, a["status"], a["text"]) for q, a in pairs]
    refusals = [s for (q, _), s in zip(pairs, scores, strict=True) if q.must_refuse]
    others = [s for (q, _), s in zip(pairs, scores, strict=True) if not q.must_refuse]
    first_asks = [answer for _, answer in pairs]
    new = [answer for answer in first_asks if not answer["cache_hit"]]
    repeats = [(q, answers[q.reworded]) for q in questions if q.reworded]
    hits = [answer for _, answer in repeats if answer["cache_hit"]]
    repeats_right = [
        eval_scoring.score(q, answer["status"], answer["text"]).right for q, answer in repeats
    ]
    asked = {q.text for q in questions} | {q.reworded for q in questions}
    no_answer = [
        entry for entry in log
        if entry["status"] == assistant.FAILED and entry["text"] != assistant.STOPPED
        and entry["question"] in asked
    ]  # fmt: skip
    seconds = [answer["seconds"] for answer in new]

    rows = [
        ("Completely right", _share([s.right for s in scores])),
        ("Numbers right", _share([s.numbers for s in others])),
        ("Citations right", _share([s.citations for s in others])),
        ("Right region named, or no cause claimed, where tested", _share(
            [s.wording for s in others])),
        ("Declined when it should", _share([s.refusal for s in refusals])),
        ("Declined when it should not", f"{sum(not s.refusal for s in others)} of {len(others)}"),
        ("Says 'below normal' or similar instead of '5-year trailing normal' (not in the score)",
         f"{sum(bool(eval_scoring.LOOSE_NORMAL.search(a['text'])) for a in first_asks)} "
         f"of {len(first_asks)}"),
        ("Average cost per new answer, at paid-plan prices", _average_cost(new)),
        ("Average time per new answer", f"{statistics.mean(seconds):.1f} seconds"),
        ("Slowest new answer", f"{max(seconds):.1f} seconds"),
        ("Reworded repeats answered from the cache", f"{len(hits)} of {len(repeats)}"),
        ("Reworded repeats completely right", _share(repeats_right)),
        ("Different question wrongly answered from the cache",
         f"{len(first_asks) - len(new)} of {len(first_asks)}"),
        ("Tries that got no answer from the provider, asked again later", str(len(no_answer))),
    ]  # fmt: skip
    if hits:
        rows.insert(
            11,
            ("Average time and cost of a cached answer",
             f"{statistics.mean(hit['seconds'] for hit in hits):.1f} seconds, "
             f"{_average_cost(hits)}"),
        )  # fmt: skip
    lines = ["| What | Result |", "|---|---|", *(f"| {name} | {value} |" for name, value in rows)]

    for title, group_of in (
        ("Kind of question", lambda q, a: q.group),
        ("Answered by", lambda q, a: _answered_by(a)),
    ):
        groups = {}
        for (question, answer), result in zip(pairs, scores, strict=True):
            groups.setdefault(group_of(question, answer), []).append(result.right)
        lines += ["", f"| {title} | Completely right |", "|---|---|"]
        lines += [f"| {name} | {_share(results)} |" for name, results in groups.items()]
    return "\n".join(lines)


def describe(question):
    """Say what a right answer contains."""
    if question.must_refuse:
        return "must decline"
    parts = [f"{fact.label} {fact.value:,.3f} {fact.unit}" for fact in question.facts]
    parts += question.names
    if question.more_than:
        parts.append("{} has more than {}".format(*question.more_than))
    if question.no_cause:
        parts.append("no claim about a cause")
    return ", ".join(parts)


def report(name, questions, tables, log):
    """Return the scorecard followed by every answer, for checking by hand."""
    newest = tables["storage_weekly"]["period_end"].max()
    lines = [
        f"## Assistant evaluation: {name}", "",
        f"Data through the week ending {newest:%Y-%m-%d}. Asked from {log[0]['asked_at'][:10]} "
        f"to {log[-1]['asked_at'][:10]}. Command: `python -m basis.agent.evals --name {name}`.",
        "", scorecard(questions, log), "", "### Every answer",
    ]  # fmt: skip
    answers = finished_answers(log)
    for question in questions:
        for text in filter(None, (question.text, question.reworded)):
            answer = answers[text]
            result = eval_scoring.score(question, answer["status"], answer["text"])
            verdict = "Right" if result.right else f"Wrong: {'; '.join(result.problems)}"
            source = "cache" if answer["cache_hit"] else _answered_by(answer)
            lines += [
                "", f"**{text}**", "", f"- {verdict}", f"- Expected: {describe(question)}",
                f"- Answer: {' '.join(answer['text'].split())}",
                f"- Status: {answer['status']}, by {source}, {answer['seconds']} seconds",
                *(f"- SQL: `{' '.join(sql.split())}`" for sql in answer["sql"]),
            ]  # fmt: skip
            if answer["closest_match"] is not None:
                lines.append(f"- Similarity to the closest saved question: "
                             f"{answer['closest_match']:.3f}")  # fmt: skip
            lines += [f"- Note: {note}" for note in answer["notes"]]
            if not result.right:
                lines += [f"- Step: {' '.join(step.split())}" for step in answer["steps"]]
    return "\n".join(lines) + "\n"


def save_metrics(text, path=METRICS):
    """Add the scorecard, without the answers, to the metrics log."""
    section = text.split("\n### Every answer")[0].rstrip()
    heading = section.splitlines()[0]
    metrics = path.read_text("utf-8")
    if heading in metrics.splitlines():
        raise RuntimeError(f"{path.name} already has a section '{heading.lstrip('# ')}'")
    path.write_text(f"{metrics.rstrip()}\n\n{section}\n", encoding="utf-8")


def save_for_dashboard(questions, tables, log, path=SAVED_ANSWERS):
    """Save the first answer to every question, right or wrong, for the Ask Basis page."""
    answers = finished_answers(log)
    saved = []
    for question in questions:
        answer = answers[question.text]
        saved.append(
            {
                "group": question.group,
                "question": question.text,
                "text": answer["text"],
                "status": answer["status"],
                "right": eval_scoring.score(question, answer["status"], answer["text"]).right,
                "answered_by": _answered_by(answer),
                "seconds": answer["seconds"],
                "sql": answer["sql"],
            }
        )
    newest = tables["storage_weekly"]["period_end"].max()
    content = {
        "asked_on": log[-1]["asked_at"][:10],
        "newest_week": f"{newest:%Y-%m-%d}",
        "answers": saved,
    }
    path.write_text(json.dumps(content, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def main(arguments=None):
    parser = argparse.ArgumentParser(prog="python -m basis.agent.evals", description=__doc__)
    parser.add_argument("--name", required=True, help="a name for this run, such as before")
    parser.add_argument("--data-from", help="use the data of this earlier run, to compare the two")
    parser.add_argument("--save", action="store_true", help="add the scorecard to METRICS.md")
    parser.add_argument(
        "--dashboard", action="store_true", help="save the answers for the dashboard"
    )
    options = parser.parse_args(arguments)
    for name in filter(None, (options.name, options.data_from)):
        if Path(name).name != name or name in (".", ".."):
            parser.error("the name of a run must be a plain word")
    folder = EVALS_DIR / options.name
    again = f"python -m basis.agent.evals --name {options.name}"
    try:
        source = config.GOLD_DIR
        if options.data_from:
            source = EVALS_DIR / options.data_from / "gold"
        tables = copy_gold(source, folder)
        questions = eval_questions.build(tables)
        wanted = {q.text for q in questions} | {q.reworded for q in questions if q.reworded}
        # A finished run is only scored again. That needs no key and no requests.
        if not wanted <= set(finished_answers(read_log(folder))):
            client = LlmClient(config.get_llm_settings())
            basis = assistant.Assistant(client, folder / "gold", folder)
            check_same_assistant(folder, basis.version)
            if not ask_all(basis, questions, folder):
                left = len(wanted - set(finished_answers(read_log(folder))))
                print(f"\nNot finished: {left} of {len(wanted)} left. To carry on, run: {again}")
                return 1
        text = report(options.name, questions, tables, read_log(folder))
        path = folder / "report.md"
        path.write_text(text, encoding="utf-8")
        print(f"\n{text.split('### Every answer')[0]}\nEvery answer: {path}")
        if options.save:
            save_metrics(text)
            print(f"Added to {METRICS.name}")
        if options.dashboard:
            save_for_dashboard(questions, tables, read_log(folder))
            print(f"Saved {SAVED_ANSWERS}")
    except RuntimeError as error:
        print(f"Stopped: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print(f"\nStopped. To carry on, run: {again}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
