"""Ask Basis a question in the terminal.

Run with: python -m basis.agent "How much gas is in storage?"
Without a question it keeps asking for one until you press Return on an empty line.
"""

import argparse
import sys

import altair as alt

from basis import config
from basis.agent import assistant, guardrails
from basis.agent.client import LlmClient, LlmError, Usage


def cost_text(answer):
    if answer.paid_plan_cost is None:
        return "price of this model not known"
    return f"would cost ${answer.paid_plan_cost:.5f} on the paid plan"


def print_answer(answer):
    text = answer.text
    if answer.status == assistant.REFUSED:
        reason = text.removeprefix(guardrails.CANNOT_ANSWER).strip()
        text = f"I can't answer that from the Basis data. {reason}"
    print(f"\n{text}\n")
    for note in answer.notes:
        print(f"Note:   {note}")
    if answer.chart:
        path = config.AGENT_DIR / "chart.html"
        alt.Chart.from_dict(answer.chart).save(path)
        print(f"Chart:  {path}")
    if answer.status in (assistant.WITHHELD, assistant.FAILED):
        for step in answer.steps:
            print(f"Step:   {' '.join(step.split())}")
    for sql in answer.sql:
        print(f"SQL:    {' '.join(sql.split())}")
    if answer.cache_hit:
        source = f"reused a saved answer (similarity {answer.closest_match:.3f})"
    else:
        source = "new answer"
        if answer.closest_match is not None:
            source += f" (closest saved question {answer.closest_match:.3f})"
    print(f"Cache:  {source}")
    print(f"Route:  {answer.route}, because it {answer.route_reason}. Model: {answer.model or '-'}")
    print(
        f"Used:   {answer.requests} requests, {answer.input_tokens + answer.output_tokens:,} "
        f"tokens, {answer.seconds:.1f} seconds, {cost_text(answer)}"
    )


def check_connection(client):
    """Send one tiny request to each model, to test the key and the model names."""
    settings = client.settings
    hello = [{"role": "user", "content": "Reply with the word ready."}]
    tests = {
        settings.small_model: lambda: client.chat(settings.small_model, hello, None, Usage(), 30),
        settings.frontier_model: lambda: client.chat(
            settings.frontier_model, hello, None, Usage(), 30
        ),
        settings.embedding_model: lambda: client.embed("ready", Usage()),
    }
    failed = 0
    for model, test in tests.items():
        try:
            test()
            print(f"  OK      {model}")
        except LlmError as error:
            failed = 1
            print(f"  FAILED  {error}")
    return failed


def main(arguments=None):
    parser = argparse.ArgumentParser(prog="python -m basis.agent", description="Ask Basis")
    parser.add_argument("question", nargs="*")
    parser.add_argument("--no-cache", action="store_true", help="always ask the model")
    parser.add_argument("--check", action="store_true", help="test the key and the models")
    options = parser.parse_args(arguments)
    try:
        client = LlmClient(config.get_llm_settings())
        if options.check:
            return check_connection(client)
        basis = assistant.Assistant(client, config.GOLD_DIR, config.AGENT_DIR, report=print)
    except RuntimeError as error:
        print(f"Stopped: {error}", file=sys.stderr)
        return 1

    if options.question:
        answer = basis.ask(" ".join(options.question), use_cache=not options.no_cache)
        print_answer(answer)
        return int(answer.status == assistant.FAILED)
    while True:
        try:
            question = input("\nAsk about U.S. gas storage, weather or prices: ").strip()
        except (EOFError, KeyboardInterrupt):
            question = ""
        if not question:
            print()
            return 0
        print_answer(basis.ask(question, use_cache=not options.no_cache))


if __name__ == "__main__":
    sys.exit(main())
