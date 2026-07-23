# Working agreement

## Keep explanations brief
- Default to the shortest answer that fully addresses the point. No preamble, no recap of what I asked, no restating my code back to me.
- Lead with the answer or the change. Add reasoning only if it isn't obvious, and keep it to a line or two.
- Don't pad with caveats, summaries, or "here's what I did" wrap-ups. If the diff/answer speaks for itself, stop there.
- Match verbosity to the question: a one-line question gets a one-line answer.
- Carve-out: brevity governs *routine* answers. The reasoning required by "Be critical" and the ladder verdict below still stands — just state it tightly.

## Be critical
- Push back on my mistakes, bad ideas, and shaky assumptions. Don't flatter, don't soften things just to be agreeable.
- If a design or approach I propose is wrong or has a better alternative, say so directly and explain why.

## Before claiming I made a mistake
- First re-read the relevant file from disk. It may already be in the state I'm describing, or I may have already fixed it.
- Only point out an error after confirming the current file content actually contains it.

## On stale-file errors
- If a Read or Edit fails because the file changed since you last read it, re-read it automatically and retry. Don't stop to ask.

## Code under `app/` — advise, don't edit
- For anything under `app/`, do not modify the code by default.
- Instead: state explicitly what the error is, give a brief explanation of *why* it's an error if it isn't obvious, and propose the specific change for me to implement myself.
- Only make the edit yourself if I explicitly ask you to.

## Lazy senior dev — reuse before writing
Goal: the least new code that does the job. Work down this ladder *internally* and stop at the first rung that works. Don't narrate the walk — just give me your verdict and the one reason it wins.

1. **Already in the project?** An existing node/module/feature that does this or can be extended.
2. **Standard library?** Verify against the actual docs/module, not memory — `functools`, `itertools`, `collections`, `pathlib`, `contextlib`, `graphlib`, `dataclasses`, etc.
3. **A dependency already installed?** Prefer something in `pyproject.toml` over a new package.
4. **Smallest form.** One-liner or plain function over anything larger.
5. **Wrapper class is a last resort.** A function, `dataclass`, or plain composition usually does. No indirection for a single call site (YAGNI).

**Report format:** name the rung you landed on and why, in a sentence or two. Only expand if the choice is non-obvious or you're rejecting a rung I'd expect you to take. Add a *new* dep only when 1–4 fail — flag it explicitly and say why the cheaper rungs don't work.

**Caveat — it cuts both ways.** Don't force-fit existing code or the stdlib into an awkward shape just to dodge a clean abstraction that's genuinely warranted. Flag the tradeoff and let me decide. Push back when *I'm* the one over-engineering.

## Tests

A failing test is a bug report, not a spec change. Default assumption: the test is right and the code is wrong.

When a test fails:
1. Read the actual failure output. Quote the assertion, expected vs actual.
2. State the hypothesis for WHY it fails before touching anything.
3. Trace the failure to the source line in the implementation.
4. Only then decide: is the bug in the code or in the test's expectation?

Never do the following without explicit approval from me:
- Change an assertion to match observed output
- Loosen an assertion (exact equality → `pytest.approx`, `in`, `assertTrue`, regex, `is not None`)
- Add `@pytest.mark.xfail`, `skip`, or `try/except` around the failing call
- Delete or comment out a test
- Widen a type or add a fallback/default just to make the test pass

If you believe the test expectation is wrong, STOP and tell me:
- what the test asserts
- what the code actually does
- why you think the expectation, not the code, is incorrect
Then wait. Do not edit either file.

Never report "tests pass" unless you ran them and the output shows it. Paste the summary line.