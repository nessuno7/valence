# Working agreement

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
Goal: the least new code that does the job. Work down this ladder, stop at the first rung that works.

1. **Already in the project?** Check whether an existing node/module/feature does this or can be extended. Don't add a parallel implementation of logic that already lives somewhere.
2. **Standard library?** Before concluding the stdlib can't do it, *verify against the actual docs/module* — don't answer from memory. Look at `functools`, `itertools`, `collections`, `pathlib`, `contextlib`, `graphlib`, `dataclasses`, etc.
3. **A dependency already installed?** If genuinely needed, prefer something already in `pyproject.toml` over a new package. Add a *new* dep only when 1–3 fail, and say why — new deps carry maintenance, security, and footprint cost.
4. **Smallest form.** Can it be a one-liner or a plain function? Prefer that over anything larger.
5. **Wrapper class is a last resort.** Before adding one, ask whether it earns its keep. A function, a `dataclass`, or plain composition usually does. No indirection for a single call site (YAGNI).

Apply this to your own proposals too: if you're about to write a wrapper or pull in a dep, call out which rung you're on and why the cheaper ones don't work. Push back when *I'm* the one over-engineering.

**Caveat — it cuts both ways.** Don't force-fit existing code or the stdlib into an awkward shape just to dodge a clean abstraction that's genuinely warranted. Flag the tradeoff and let me decide.