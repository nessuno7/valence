"""Vendored business-name grouping (entity resolution) library.

Self-contained copy of the `grouping` package -- ai-pipeline depends on nothing
external for this. Import lazily INSIDE a node's execute() (it pulls in polars /
rapidfuzz, which must not load in the Temporal workflow sandbox).

Public API:
    run(df, col)          -> (clustered_df, flagged_pairs)   main entry point
    classify(a, b, score) -> "match" | "ask" | "no"          pairwise decision
    parse(df, col)        -> df with norm/legal_form/business_name columns
    normalize(col)        -> polars expression
    write_decisions(...)  -> persist the ask queue to JSON
    apply_decisions(...)  -> re-cluster grouped rows from reviewer decisions
"""

from .pipeline import run, classify, parse, normalize, write_decisions, apply_decisions

__all__ = ["run", "classify", "parse", "normalize", "write_decisions", "apply_decisions"]
