"""
Group Italian business names (ragione sociale) by likely-same entity, polars-first.

Pipeline:
  0. parse      -> normalize (+ glue single-letter acronyms), strip descriptor,
                   split legal_form / business_name
  1. partition  -> formed vs null; peel off tiny (probable-misparse) form buckets
  2. exact      -> identical (legal_form, business_name) collapse for free
  3. classify   -> within each *solid* form bucket, align the words of each
                   candidate pair and decide match / ask / no-match
  4. reconcile  -> null + tiny-bucket rows matched against the solid pool
  5. union-find -> final group_id, write out

MATCHING RULE (the heart of stage 3/4) -- see classify():
  Align the two names' words to their best counterpart, then label each pair:
    EXACT (0 edits) | NEAR (<=1 char) | FAR (more) | EXTRA (unpaired word)
    - any FAR                       -> NO MATCH
    - extras on both sides          -> NO MATCH   (FAR-forced)
    - > ASK_MAX_EXTRA extra words   -> NO MATCH
    - all EXACT, no extras          -> MATCH
    - otherwise (some NEAR / a few   -> ASK   (review queue)
      extras, no FAR)
  A shared word matches perfectly and so contributes nothing -- the *rarest*
  word decides. That kills "CERAMICA CIELO" vs "CERAMICA EURO" without any
  frequency list, and never lets a long shared word mask a distinguishing one.

HARD RULE: two non-null, DIFFERENT legal forms are never the same entity. The
form is a hard equality gate, so different-form names never even meet in stages
2-3. Stage 4 only ever assigns a form to rows that had none (null).

Deps: polars, rapidfuzz (base) + string-grouper, pandas (optional "large" extra,
only needed above AUTO_BACKEND_CUTOFF unique names).
"""

import re
import json
import argparse
import unicodedata
import polars as pl
from importlib import resources

from rapidfuzz import fuzz, process
from rapidfuzz.distance import Levenshtein

# ====================================================================
# CONFIG
# ====================================================================
CAND_FLOOR = 0.60   # cheap pre-filter for candidate pairs; classify() decides
NEAR_MAX_EDITS = 1  # word pair within this many char edits is "NEAR" (-> ask)
ASK_MAX_EXTRA = 2   # subset: at most this many extra words on one side -> ask
LONG_AUTO_SIM = 0.90  # names with >2 words and >= this similarity auto-merge (no flag)
TINY_BUCKET = 2     # form buckets with <= this many rows are probable misparses,
                    # audited like nulls.  TODO: tune / make corpus-relative.
AUTO_BACKEND_CUTOFF = 5000   # unique names above which TF-IDF replaces rapidfuzz

# config ships inside this package (special_function/config/*.json) and is loaded
# via importlib.resources, resolved relative to THIS package -- so it works
# regardless of the package name it's vendored under or how the app is run.
def _load_config(name: str) -> dict:
    return json.loads(
        (resources.files(__package__) / "config" / name).read_text(encoding="utf-8")
    )

FORME = _load_config("forme_sociali.json")
DESCRITTORI = _load_config("descrittori.json")

# two flat lists of acronyms, compared in UPPERCASE against the normalized name
ONE_WORD = [k.upper() for k in FORME["one_word"]]
TWO_WORD = [k.upper() for k in FORME["two_word"]]

# trailing qualifier tokens that follow a base form ("SRL CONS", "SPA SB",
# truncated "SPA CON"): NOT distinct legal forms -> drop them and keep the base
# form, so "ALFA SRL" and "ALFA SRL CONS" group together.  (SB = Società Benefit,
# CR = capitale ridotto, CON(S) = consortile -- all qualifications, not forms.)
FORM_QUALIFIERS = ["SB", "CR", "CON", "CONS", "SOC"]

# descriptor label -> what a difference in it implies ("ask" | "auto" | "separate")
DESC_VERDICT = {label: spec["verdict"] for label, spec in DESCRITTORI.items()}
# descriptor label -> single case-insensitive regex; "(?i)" makes every pattern
# match regardless of casing, so it works against the UPPERCASED normalized name.
DESC_PATTERN = {
    label: "(?i)" + "|".join(spec["patterns"])
    for label, spec in DESCRITTORI.items()
}


# ====================================================================
# Stage 0 -- parse
# ====================================================================
# glue runs of single letters back into one token: "S R L" -> "SRL", "A G" -> "AG".
# (Rust regex has no replace-callback, so this one step runs in Python.)
_GLUE_RE = re.compile(r"\b(?:[A-Z0-9]\s){1,}[A-Z0-9]\b")


def _fold(s: str) -> str:
    # fold accents to ASCII (SOCIETÀ -> SOCIETA, GIÀ -> GIA) instead of dropping them
    return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()


def _glue(s: str) -> str:
    return _GLUE_RE.sub(lambda m: m.group().replace(" ", ""), s)


def normalize(col: str) -> pl.Expr:
    """Fold accents, strip everything that is not a letter/digit/&, collapse
    spaces, uppercase, then glue spaced single-letter acronyms (S P A -> SPA)."""
    return (
        pl.col(col)
        .map_elements(_fold, return_dtype=pl.String)
        .str.replace_all(r"\.", "")              # "S.R.L." -> "SRL"
        .str.replace_all(r"[^a-zA-Z0-9&\s]", " ")
        .str.replace_all(r"\s+", " ")
        .str.strip_chars()
        .str.to_uppercase()
        .map_elements(_glue, return_dtype=pl.String)
    )


def parse(df: pl.DataFrame, col: str) -> pl.DataFrame:
    """Add norm, descriptor, legal_form, business_name. Order: descriptor -> form."""
    df = df.with_columns(normalize(col).alias("norm"))

    # descriptor label: first pattern (in JSON order) wins -> build inside-out
    label = pl.lit(None, dtype=pl.Utf8)
    for lbl, pat in reversed(list(DESC_PATTERN.items())):
        label = pl.when(pl.col("norm").str.contains(pat)).then(pl.lit(lbl)).otherwise(label)
    df = df.with_columns(label.alias("descriptor"))

    # strip every descriptor phrase from the working string before form detection
    stripped = pl.col("norm")
    for pat in DESC_PATTERN.values():
        stripped = stripped.str.replace_all(pat, " ")
    df = df.with_columns(
        stripped.str.replace_all(r"\s+", " ").str.strip_chars().alias("_stripped")
    )

    # legal form detection on the trailing tokens:
    #   1. last token in one-word forms
    #   2. last two tokens in two-word forms
    #   3. truncated two-word form, e.g. "SPA CON(S)": the token before a short
    #      bit of junk is a one-word form -> use it, drop both, KEEP form = "SPA"
    #      (we do NOT invent "SPA CONS"; just group it under SPA).
    toks = pl.col("_stripped").str.split(" ")
    last1 = toks.list.last()
    last2 = toks.list.slice(-2).list.join(" ")
    prev1 = toks.list.slice(-2).list.first()      # second-to-last token
    trunc = (
        prev1.is_in(ONE_WORD)
        & ~last1.is_in(ONE_WORD)
        & last1.is_in(FORM_QUALIFIERS)
    )
    n_form = (
        pl.when(last1.is_in(ONE_WORD)).then(pl.lit(1))
        .when(last2.is_in(TWO_WORD)).then(pl.lit(2))
        .when(trunc).then(pl.lit(2))
        .otherwise(pl.lit(0))
    )
    legal_form = (
        pl.when(last1.is_in(ONE_WORD)).then(last1)
        .when(last2.is_in(TWO_WORD)).then(last2)
        .when(trunc).then(prev1)
        .otherwise(None)
    )
    business_name = toks.list.slice(0, toks.list.len() - n_form).list.join(" ")

    return df.with_columns(
        legal_form.alias("legal_form"),
        business_name.alias("business_name"),
    ).drop("_stripped")


# ====================================================================
# the matching rule: align words, label pairs, decide
# ====================================================================
def classify(a: str, b: str, score: float | None = None) -> str:
    """Return "match" | "ask" | "no" for two business names. `score` is the
    candidate similarity, used only for the long-name auto-merge override."""
    ta, tb = a.split(), b.split()
    if not ta or not tb:
        return "no"

    # single-word names: only an exact match counts. A 1-char letter difference
    # is a different entity (scrap), not an ask. (Period-only differences can't
    # reach here -- normalize() already erases periods, so "A.C.M.A." and "ACMA"
    # are identical by this point and match exactly.)
    if len(ta) == 1 and len(tb) == 1:
        return "match" if ta[0] == tb[0] else "no"

    # greedily pair every word of the shorter name to its closest word in the
    # longer name; whatever is left over in the longer name is EXTRA.
    short, long = (ta, tb) if len(ta) <= len(tb) else (tb, ta)
    pool = list(long)
    labels = []
    for w in short:
        best_j, best_d = 0, None
        for j, c in enumerate(pool):
            d = Levenshtein.distance(w, c)
            if best_d is None or d < best_d:
                best_j, best_d = j, d
        labels.append("EXACT" if best_d == 0 else
                      "NEAR" if best_d <= NEAR_MAX_EDITS else "FAR")
        pool.pop(best_j)
    extra = len(pool)

    if "FAR" in labels:
        return "no"
    if extra > ASK_MAX_EXTRA:
        return "no"
    if extra == 0 and all(l == "EXACT" for l in labels):
        return "match"
    # All words paired and none FAR: every word matches within NEAR_MAX_EDITS.
    # The word-level alignment is already the precise check — no need for the
    # coarse pre-filter score (which changes backend above AUTO_BACKEND_CUTOFF
    # and can be lower than expected for near-duplicates).
    if extra == 0 and "FAR" not in labels:
        return "match"
    # Some extra unpaired words but high overall similarity -> auto-merge.
    if score is not None and score >= LONG_AUTO_SIM and min(len(ta), len(tb)) >= 2:
        return "match"
    return "ask"


# ====================================================================
# union-find
# ====================================================================
class UnionFind:
    def __init__(self, items):
        self.parent = {x: x for x in items}

    def find(self, x):
        root = x
        while self.parent[root] != root:
            root = self.parent[root]
        while self.parent[x] != root:
            self.parent[x], x = root, self.parent[x]
        return root

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[ra] = rb


# ====================================================================
# candidate generation (rapidfuzz small, TF-IDF large) -- pre-filter only
# ====================================================================
def within_candidates(names, floor=CAND_FLOOR):
    """Unordered (a, b, score) candidate pairs among `names` with sim >= floor."""
    if len(names) < 2:
        return []
    if len(names) <= AUTO_BACKEND_CUTOFF:
        return _within_rapidfuzz(names, floor)
    return _within_tfidf(names, floor)


def _within_rapidfuzz(names, floor):
    out, seen = [], set()
    for i, c in enumerate(names):
        for other, sc, j in process.extract(
            c, names, scorer=fuzz.token_sort_ratio,
            score_cutoff=floor * 100, limit=None,
        ):
            if j == i:
                continue
            key = (i, j) if i < j else (j, i)
            if key in seen:
                continue
            seen.add(key)
            out.append((names[key[0]], names[key[1]], sc / 100.0))
    return out


def _tfidf_backend(n):
    """Import the optional TF-IDF backend, or raise a clear install hint."""
    try:
        import pandas as pd
        from string_grouper import match_strings
        return pd, match_strings
    except ImportError as e:
        raise RuntimeError(
            f"{n} unique names exceeds AUTO_BACKEND_CUTOFF={AUTO_BACKEND_CUTOFF}, "
            "which needs the TF-IDF candidate backend (string-grouper + pandas). "
            "Install it with:  pip install 'grouping[large]'"
        ) from e


def _within_tfidf(names, floor):
    pd, match_strings = _tfidf_backend(len(names))
    s = pd.Series(names)
    m = match_strings(s, min_similarity=floor, ngram_size=3, max_n_matches=100)
    m = m[m["left_index"] < m["right_index"]]
    return [(names[int(l)], names[int(r)], float(v))
            for l, r, v in zip(m["left_index"], m["right_index"], m["similarity"])]


def cross_best(master, queries, floor=CAND_FLOOR):
    """For each query name, its single best master candidate >= floor.
    Returns {query_name: (master_name, score)}."""
    if not master or not queries:
        return {}
    if max(len(master), len(queries)) <= AUTO_BACKEND_CUTOFF:
        return _cross_rapidfuzz(master, queries, floor)
    return _cross_tfidf(master, queries, floor)


def _cross_rapidfuzz(master, queries, floor):
    out = {}
    for q in queries:
        hit = process.extractOne(
            q, master, scorer=fuzz.token_sort_ratio, score_cutoff=floor * 100
        )
        if hit:
            out[q] = (hit[0], hit[1] / 100.0)
    return out


def _cross_tfidf(master, queries, floor):
    pd, match_strings = _tfidf_backend(max(len(master), len(queries)))
    ms, qs = pd.Series(master), pd.Series(queries)
    m = match_strings(ms, qs, min_similarity=floor)   # left=master, right=query
    out = {}
    for q, mn, sc in zip(m["right_side"], m["left_side"], m["similarity"]):
        sc = float(sc)
        if q not in out or sc > out[q][1]:
            out[q] = (mn, sc)
    return out


# ====================================================================
# orchestration
# ====================================================================
def run(df: pl.DataFrame, col: str, verbose: bool = False):
    df = parse(df, col).with_row_index("idx")
    uf = UnionFind(df["idx"].to_list())
    flagged: list[dict] = []

    def flag(kind, a, a_form, b, b_form, score):
        flagged.append({
            "kind": kind, "a": a, "a_form": a_form, "b": b, "b_form": b_form,
            "score": round(float(score), 4), "decision": None,
        })

    formed = df.filter(pl.col("legal_form").is_not_null())
    nulls = df.filter(pl.col("legal_form").is_null())

    # tiny (probable-misparse) form buckets are audited alongside the nulls
    sizes = formed.group_by("legal_form").len()
    tiny_forms = sizes.filter(pl.col("len") <= TINY_BUCKET)["legal_form"].to_list()
    tiny = formed.filter(pl.col("legal_form").is_in(tiny_forms))
    solid = formed.filter(~pl.col("legal_form").is_in(tiny_forms))
    audit = pl.concat([nulls, tiny])

    # ---- Stage 2: exact (legal_form, business_name) collapse (nulls group too) --
    for _key, grp in df.group_by(["legal_form", "business_name"]):
        idxs = grp["idx"].to_list()
        for i in idxs[1:]:
            uf.union(idxs[0], i)

    # ---- Stage 3: align-and-classify within each solid form bucket -------------
    for (lf,), bucket in solid.group_by(["legal_form"]):
        agg = bucket.group_by("business_name").agg(pl.col("idx").min().alias("rep"))
        rep = dict(zip(agg["business_name"].to_list(), agg["rep"].to_list()))
        for a, b, sc in within_candidates(list(rep)):
            verdict = classify(a, b, sc)
            if verdict == "match":
                uf.union(rep[a], rep[b])
            elif verdict == "ask":
                flag("within", a, lf, b, lf, sc)

    # ---- Stage 4: reconcile audit (null + tiny) against the solid pool ---------
    bn_to_forms: dict[str, list[tuple[str, int]]] = {}
    if solid.height:
        magg = solid.group_by(["business_name", "legal_form"]).agg(
            pl.col("idx").min().alias("rep")
        )
        for bn, lf, rep in magg.iter_rows():
            bn_to_forms.setdefault(bn, []).append((lf, rep))

    adopt: dict[int, str] = {}      # null idx -> adopted legal form (merged)
    if bn_to_forms and audit.height:
        matches = cross_best(list(bn_to_forms), audit["business_name"].unique().to_list())

        # nulls: no form to violate -> a clean match adopts the form and merges
        for (bn,), grp in nulls.group_by(["business_name"]):
            hit = matches.get(bn)
            if not hit:
                continue
            master_name, sc = hit
            verdict = classify(bn, master_name, sc)
            if verdict == "no":
                continue
            forms = bn_to_forms[master_name]
            if len({f for f, _ in forms}) > 1:           # matched 2+ forms -> ambiguous
                flag("ambiguous", bn, None, master_name, "(2+ forms)", sc)
                continue
            form, rep = forms[0]
            if verdict == "match":
                for idx in grp["idx"].to_list():
                    uf.union(idx, rep)
                    adopt[idx] = form
            else:                                        # "ask"
                flag("cross", bn, None, master_name, form, sc)

        # tiny buckets: the row HAS a form -> hard rule forbids cross-form merge;
        # surface near-matches for review only.
        for (bn, own), grp in tiny.group_by(["business_name", "legal_form"]):
            hit = matches.get(bn)
            if not hit:
                continue
            master_name, sc = hit
            if classify(bn, master_name) == "no":
                continue
            mforms = ",".join(sorted({f for f, _ in bn_to_forms[master_name]}))
            flag("tiny", bn, own, master_name, mforms, sc)

    # ---- Stage 5: finalize -----------------------------------------------------
    roots = {idx: uf.find(idx) for idx in df["idx"].to_list()}
    dense = {r: i for i, r in enumerate(sorted(set(roots.values())))}
    gid = {idx: dense[r] for idx, r in roots.items()}
    gid_df = pl.DataFrame(
        {"idx": list(gid), "group_id": list(gid.values())}
    ).with_columns(pl.col("idx").cast(pl.UInt32), pl.col("group_id").cast(pl.Int64))
    df = df.join(gid_df, on="idx", how="left")

    if adopt:
        ad_df = pl.DataFrame(
            {"idx": list(adopt), "adopted_form": list(adopt.values())}
        ).with_columns(pl.col("idx").cast(pl.UInt32))
        df = (
            df.join(ad_df, on="idx", how="left")
            .with_columns(pl.coalesce(["adopted_form", "legal_form"]).alias("legal_form"))
            .drop("adopted_form")
        )

    if verbose:
        kinds = {}
        for f in flagged:
            kinds[f["kind"]] = kinds.get(f["kind"], 0) + 1
        print(f"{df.height} rows -> {df['group_id'].n_unique()} clusters | "
              f"solid {solid.height} / audit {audit.height} "
              f"(null {nulls.height} + tiny {tiny.height}) | "
              f"{len(adopt)} nulls reconciled | {len(flagged)} flagged {kinds}")

    return df.sort("group_id"), flagged


def write_decisions(flagged, path):
    """Persist flagged pairs as a review queue. `decision` is None (unreviewed);
    a human (or an external triage step) later sets it to true/false."""
    with open(path, "w") as f:
        json.dump(flagged, f, indent=2, ensure_ascii=False)
    return flagged


# ====================================================================
# apply human review back onto the clustering
# ====================================================================
_YES = {"yes", "y", "true", "t", "1", "keep", "same", "merge"}
_NO = {"no", "n", "false", "f", "0", "different", "diff", "separate"}


def _decision_bool(v) -> bool | None:
    """Coerce a review cell (yes/no/true/false/1/0/blank) to True/False/None.
    Anything unrecognised or blank -> None (no instruction)."""
    if v is None or isinstance(v, bool):
        return v
    s = str(v).strip().lower()
    if s in _YES:
        return True
    if s in _NO:
        return False
    return None  # "", "nan", "none", or anything we don't recognise


def _norm_form(v) -> str | None:
    """Normalise a legal-form cell so a review value and a grouped value compare
    equal: None / "" / NaN / "none" all collapse to None."""
    if v is None:
        return None
    s = str(v).strip()
    return None if s == "" or s.lower() in ("nan", "none") else s


def apply_decisions(
    grouped: pl.DataFrame, review: pl.DataFrame, decision_col: str = "manual_decision"
) -> pl.DataFrame:
    """Re-cluster the grouped rows from a reviewer's decisions.

    `grouped` is the output of run() (carries group_id, legal_form, business_name
    plus the original columns); `review` is the review sheet (kind, a, a_form, b,
    b_form, ..., decision, manual_decision). For each pair, the decision is taken
    from `decision_col`, falling back to the model's `decision` column. A truthy
    decision MERGES the two names' rows into one group; a falsy or blank decision
    leaves the pipeline's clustering as-is (ask pairs were never auto-merged, so a
    "no" is simply the current state). Returns `grouped` with a recomputed,
    densified group_id.
    """
    g = grouped.with_row_index("_row")
    uf = UnionFind(g["_row"].to_list())

    # seed the union-find with the existing clustering
    for (_gid,), grp in g.group_by(["group_id"]):
        idxs = grp["_row"].to_list()
        for i in idxs[1:]:
            uf.union(idxs[0], i)

    # (business_name, legal_form) -> rows, to resolve each side of a pair
    key_rows: dict[tuple[str, str | None], list[int]] = {}
    lf_col = g["legal_form"].to_list() if "legal_form" in g.columns else [None] * g.height
    for bn, lf, row in zip(g["business_name"].to_list(), lf_col, g["_row"].to_list()):
        key_rows.setdefault((bn, _norm_form(lf)), []).append(row)

    has_decision = "decision" in review.columns
    for r in review.iter_rows(named=True):
        accept = _decision_bool(r.get(decision_col))
        if accept is None and has_decision:           # fall back to the model column
            accept = _decision_bool(r.get("decision"))
        if accept is not True:                         # only an explicit "yes" merges
            continue
        a_rows = key_rows.get((r["a"], _norm_form(r.get("a_form"))))
        b_rows = key_rows.get((r["b"], _norm_form(r.get("b_form"))))
        if not a_rows or not b_rows:
            # tiny/ambiguous rows carry a multi-form or placeholder b_form that maps
            # to no single grouped row -> nothing reliable to merge, skip.
            continue
        for rb in b_rows:
            uf.union(a_rows[0], rb)

    roots = [uf.find(row) for row in g["_row"].to_list()]
    dense = {r: i for i, r in enumerate(sorted(set(roots)))}
    return (
        g.with_columns(pl.Series("group_id", [dense[r] for r in roots]))
        .drop("_row")
        .sort("group_id")
    )


# ====================================================================
# CLI
# ====================================================================
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("csv", nargs="?")
    ap.add_argument("-c", "--column", default="Shipper Declared")
    ap.add_argument("-o", "--out", default="clustered.csv")
    ap.add_argument("--decisions", default="match_decisions.json")
    args = ap.parse_args()

    if not args.csv:
        return _demo()

    df = pl.read_csv(args.csv).with_columns(pl.col(args.column).cast(pl.Utf8).fill_null(""))
    out, flagged = run(df, args.column, verbose=True)
    out.write_csv(args.out)
    asks = [f for f in flagged if f["kind"] in ("within", "cross")]
    write_decisions(asks, args.decisions)
    print(f"-> {args.out} | {len(asks)} ask pairs -> {args.decisions} "
          f"({len(flagged)} flagged total)")


def _demo() -> None:
    names = [
        "ROSSI COSTRUZIONI SRL",
        "ROSSI COSTRUZIONI S.R.L.",          # exact after norm        -> merge
        "ROSI COSTRUZIONI SRL",              # 1-char typo (NEAR)       -> ask
        "ROSSI COSTRUZIONI SPA",             # different form           -> separate
        "CERAMICA CIELO SPA",
        "CERAMICA EURO SPA",                 # share CERAMICA, rest FAR -> no match
        "AMMEGA ITALIA SPA",
        "AMMEGA ITALIA SERVIZI SPA",         # subset (1 extra word)    -> ask
        "BIANCHI IMMOBILIARE SRL",
        "BIANCHI IMMOBILIARE",               # null -> exact match, adopts SRL, merges
        "VOLPI CONCERIE S P A",              # glued S P A -> SPA form detected
        "GIALLI SERVIZI",                    # genuine singleton (null, no match)
    ]
    df = pl.DataFrame({"ragione_sociale": names})
    out, flagged = run(df, "ragione_sociale", verbose=True)
    asks = [f for f in flagged if f["kind"] in ("within", "cross")]
    write_decisions(asks, "match_decisions.json")
    print("\n--- ASK QUEUE (-> match_decisions.json) ---")
    for f in asks:
        print(f"  [{f['kind']}] {f['a']!r} [{f['a_form']}] ~ "
              f"{f['b']!r} [{f['b_form']}]  ({f['score']})")
    print()
    with pl.Config(tbl_rows=-1, fmt_str_lengths=50, tbl_width_chars=140):
        print(out.select("group_id", "ragione_sociale", "legal_form",
                         "descriptor", "business_name"))


if __name__ == "__main__":
    main()
