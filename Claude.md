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