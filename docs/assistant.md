# Ask Basis: the AI assistant

```bash
python -m basis.agent "How much gas is in storage?"
```

Run it without a question to ask several in a row. It answers only from the gold tables, and shows the source, the SQL, the model, the tokens and the time with every answer. It runs in the terminal. The dashboard shows its saved answers to the test questions, because a public chat could use up the free plan.

## Set it up for free

1. Create a key at [Google AI Studio](https://aistudio.google.com/apikey). Do not link a billing account. The free plan [does not need one](https://ai.google.dev/gemini-api/docs/billing), and without one there is nothing to charge.
2. Add it to `.env` as `LLM_API_KEY=...`.
3. Run `python -m basis.agent --check`, which sends one tiny request to each model.

Google may use questions sent on the free plan [to improve its products](https://ai.google.dev/gemini-api/terms), so do not type anything private. Any other OpenAI-compatible provider works by changing the settings in `.env`.

## How it works

```mermaid
flowchart LR
    Q[Question] --> C{Asked before?}
    C -- yes --> A[Answer with sources]
    C -- no --> R{Simple or hard?}
    R -- simple --> S[Small model]
    R -- hard --> F[Strong model]
    S --> L[Tool loop]
    F --> L
    L <--> T[SQL, forecast, chart]
    L --> G{Numbers match the data?}
    G -- yes --> A
    G -- no, once --> L
    G -- still no --> W[Not shown]
```

| Part | File in `src/basis/agent/` | What it does |
|---|---|---|
| Loop | `assistant.py`, `run_loop` | Sends the question to the model, runs the tools it asks for, sends back the results, and repeats until there is an answer. At most 8 rounds and 60 seconds for each model |
| Tools | `tools.py` | `query_gold_sql`, `get_forecast` and `make_chart`. The model can ask for nothing else |
| Guardrails | `guardrails.py` | Compares every number in the answer with the rows it cites |
| Router | `router.py` | Sends questions that ask why, have two parts or compare regions to the strong model, and the rest to the small one |
| Cache | `cache.py` | Reuses the answer to a question that means the same |
| API client | `client.py` | Calls the provider, and waits when a limit resets within a minute |

- **SQL is read-only in layers.** Only one `SELECT` is accepted, only on the four weekly tables. It runs on a copy in memory, in a read-only transaction, without access to files or the network. It stops after 5 seconds and returns at most 60 rows.
- **Citations are checked by code, not by trust.** Each line with a number needs a citation such as `[storage_weekly, 2026-12-11]`, and the number must be in a row from that table and week. A wrong answer goes back to the model once. If it is still wrong, it is not shown.
- **Routing uses rules, not a model.** A rule is free and easy to explain, and the free plan allows only about 20 strong-model requests a day. When those run out, or the strong model is overloaded or too slow, the small model answers and a note says so.
- **Similar is not the same.** "Storage in the East" and "storage in the Midwest" look almost identical to an embedding. The cache reuses an answer only if the regions, states, numbers, months and words like highest or lowest also match.
- **New data empties the cache,** because each saved answer belongs to one version of the tables.
- **Old data is flagged by code.** The note about a newer report does not depend on the model remembering it.

Every request is logged in `data/agent/requests.jsonl`, which git ignores. The log includes each tool call and each rejected answer, so a failure can be explained. The cost shown is what the tokens would cost on Google's paid plan. The free plan charges nothing.

## Limits of the assistant

- **The offline tests do not score it.** They use a scripted stand-in for the model, so they prove that the code around it works, not that its answers are good. The evaluation below does that.
- **The check covers numbers, not meaning.** It cannot catch a real number with the wrong description, a number written as a word, or a number the model typed into its own SQL. The SQL is printed for that reason.
- **The cache's similarity limit (0.88) rests on little evidence.** It was set from one evaluation run. "How much gas is in storage in Texas?" scored 0.871 against the national question, close to the limit, so states and words about the future must also match.
- **It does not remember the conversation.** Each question stands alone.

## Score the assistant

```bash
python -m basis.agent.evals --name before
```

It asks 30 questions with known answers, 5 of which must be declined, and then 8 of them again in other words to test the cache. The scorecard is printed, and every answer is written next to the expected one in `data/agent/evals/before/report.md`.

- **The expected answers are computed, not typed in.** `eval_questions.py` works them out with pandas from the gold tables. Each run keeps its own copy of the tables, so new data cannot change the questions halfway.
- **A run can stop and carry on.** When the free plan's limit is used up, run the same command later. Finished questions are not asked again, and a wrong answer counts as finished, so running twice cannot improve the score.
- **Scoring uses rules, not a model.** `eval_scoring.py` looks for the right number, unit and direction, a citation of the right table and week, and a refusal where one is due. The question that asks why storage changed also fails if the answer claims a cause.
- **The scorecard says which model answered,** because the small model takes over when the strong one is overloaded.
- `--name after --data-from before` scores a changed assistant on the same data as the earlier run.
- `--save` adds the scorecard to `METRICS.md`. A finished run can be scored again without a key.

Results on 2026-12-23, on the same data (details, and what got worse, in [METRICS.md](../METRICS.md)):

| What | Before the fixes | After |
|---|---|---|
| Completely right | 28 of 30 | 30 of 30 |
| Declined when it should | 5 of 5 | 5 of 5 |
| Reworded repeats answered from the cache | 3 of 8 | 6 of 8 |
| Average time per new answer | 11.7 seconds | 13.2 seconds |

The fixes were made after seeing the first run, so 30 of 30 overstates how it would do on new questions. The strong model answered only 2 of the 10 hard questions in the two runs, so these scores are mostly the small model's.

What the score cannot tell:

- **30 questions is a small test.** A difference of one or two between runs can be chance, because a model does not answer the same way every time.
- **The rules can misread an unusual phrasing,** in either direction. That is why the report shows every answer.
