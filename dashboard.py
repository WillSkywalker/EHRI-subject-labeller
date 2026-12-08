import time

import pandas as pd
import streamlit as st

from cate_client import API_URL, CateAPIError, get_models, suggest_records, term_id
from ehri_terms import load_term_labels
from sparql_client import (
    DEFAULT_QUERY,
    SPARQL_ENDPOINT,
    build_input,
    build_query,
    get_countries,
    run_sparql_query,
)

LANGUAGES = {
    "English": "en",
    "German": "de",
    "French": "fr",
    "Dutch": "nl",
    "Polish": "pl",
    "Czech": "cs",
    "Hungarian": "hu",
    "Any language": None,
}

PENDING, APPROVED, DENIED = "Pending", "Approved", "Denied"
DECISIONS = [PENDING, APPROVED, DENIED]

FREE_TEXT = ":material/edit_note: Free text"
ARCHIVAL = ":material/travel_explore: EHRI archival descriptions"
FREE_TEXT_URI = "free-text"
# EHRI-CATE rejects longer texts (MAX_TEXT_CHARS in its app.py).
MAX_TEXT_CHARS = 100_000


def main():
    st.set_page_config(page_title="EHRI-CATE Subject Labeller", layout="wide")
    st.title("EHRI-CATE subject labeller")
    st.markdown(
        f"Paste a description, or fetch archival descriptions from the "
        f"[EHRI SPARQL endpoint]({SPARQL_ENDPOINT}). The "
        f"[EHRI-CATE](https://github.com/WillSkywalker/EHRI-CATE) API suggests "
        f"**EHRI Terms** subject labels for you to approve, deny or modify."
    )

    # --- SIDEBAR: CATE OPTIONS ---
    st.sidebar.title("EHRI-CATE options")
    try:
        models, default_model = get_models()
    except CateAPIError as e:
        st.error(e.detail, title="Could not load models from EHRI-CATE")
        st.stop()
    if not models:
        st.error("EHRI-CATE reports no available models.")
        st.stop()

    model = st.sidebar.selectbox(
        "Model",
        models,
        index=models.index(default_model) if default_model in models else 0,
        help="Models served by CATE's LLM proxy; the server default is preselected.",
    )
    top_k = st.sidebar.slider("Suggestions per text (top_k)", 1, 50, 5)
    candidates = st.sidebar.segmented_control(
        "Candidate terms",
        ["in-use", "full"],
        default="in-use",
        required=True,
        help="in-use: the 550 EHRI Terms used in the Portal; full: the whole vocabulary.",
    )
    thinking = st.sidebar.toggle(
        "Model reasoning (thinking)",
        value=True,
        help="Turn off for reasoning models that time out on the large term menu.",
    )
    options = {
        "model": model,
        "top_k": top_k,
        "candidates": candidates,
        "thinking": thinking,
    }

    # --- TABS ---
    tab_main, tab_doc = st.tabs(["Analysis", "Documentation"])

    with tab_main:
        source = st.segmented_control(
            "Input",
            [FREE_TEXT, ARCHIVAL],
            default=FREE_TEXT,
            required=True,
            key="source",
        )
        with st.container(border=True):
            if source == FREE_TEXT:
                free_text_input(options)
            else:
                archival_input(options)

        # Results live in session state: every review edit reruns the script.
        if "results" in st.session_state:
            render_results(st.session_state["results"])

    with tab_doc:
        st.markdown("""
        ## Documentation

        ### Overview
        This application sends descriptions to the EHRI-CATE web API (`POST /suggest`), which uses
        an LLM to suggest subject labels from the **EHRI Terms** vocabulary. A cataloguer then
        reviews every suggestion. There are two ways to provide descriptions:

        - **Free text**: paste any description, with an optional title.
        - **EHRI archival descriptions**: query the EHRI Knowledge Graph and label each record found.
          The text sent to CATE follows the recipe CATE was evaluated on: title, biographical
          history, archival history and scope and content, joined by blank lines (missing fields
          are left out).

        ### Reviewing suggestions
        In **Review**, each text has a table of suggestions:
        - **Decision**: set to *Approved* or *Denied* (everything starts as *Pending*).
          The buttons under each table approve or deny all suggestions still pending.
        - **Term**: pick another EHRI Term to modify a suggestion, then approve it. The original
          suggestion stays in the *Suggested* column, and the row is flagged as modified.

        **Review summary** shows progress and lets you download the full review (every suggestion,
        decision and final term) or only the approved terms. Decisions are kept for the current
        browser session; requesting new suggestions starts a fresh review.

        ### Options
        - **Model**: an LLM served by CATE's proxy (`GET /models`).
        - **top_k**: how many ranked suggestions to return per text.
        - **Candidate terms**: `in-use` (terms used in the Portal) or `full` (the whole vocabulary).
        - **Thinking**: let reasoning models think before answering (slower, sometimes better).

        ### Query modes (archival descriptions)
        - **Structured builder**: filter by country, keywords and description language.
        - **Raw SPARQL**: full control. The query must return `?record`, `?recordLabel` and `?text`
          (scope and content); `?bio`, `?arch` (biographical/archival history) and `?subjects`
          (space-separated EHRI Terms URIs already assigned) are optional.

        ### Already assigned
        For archival descriptions, suggestions are compared with the EHRI Terms already linked to
        the record in the knowledge graph (matched by term id), so you can see where CATE agrees
        with existing cataloguing.
        """)


def free_text_input(options):
    title = st.text_input(
        "Title (optional)",
        key="free_title",
        help="Sent to CATE before the description, as for archival records.",
    )
    text = st.text_area(
        "Description",
        key="free_text",
        height=200,
        max_chars=MAX_TEXT_CHARS,
        placeholder="For example: Letters from the Theresienstadt ghetto, 1943…",
    )
    if st.button(
        "Suggest terms",
        type="primary",
        icon=":material/sell:",
        key="run_free_text",
        disabled=not text.strip(),
        help="Starts a new review; decisions from the current one are discarded.",
    ):
        record = {
            "uri": FREE_TEXT_URI,
            "title": title.strip() or "Free text",
            "text": text,
            "input": build_input(title, "", "", text),
            "existing_terms": [],
        }
        start_review([record], query=None, started=time.time(), **options)


def archival_input(options):
    query_mode = st.segmented_control(
        "Query mode",
        ["Structured builder", "Raw SPARQL"],
        default="Structured builder",
        required=True,
        key="query_mode",
    )
    if query_mode == "Structured builder":
        available_countries = get_countries()
        col1, col2 = st.columns(2)
        selected_countries = col1.multiselect(
            "Countries", options=list(available_countries.keys())
        )
        keywords = col2.text_input("Keywords (in title or text)")
        language = col1.selectbox("Description language", list(LANGUAGES))
        limit = col2.number_input(
            "Max records (LIMIT)", min_value=1, max_value=500, value=10
        )
        query = build_query(
            country_uris=[available_countries[c] for c in selected_countries],
            keywords=keywords,
            limit=limit,
            lang=LANGUAGES[language],
        )
    else:
        query = st.text_area("SPARQL query", value=DEFAULT_QUERY, height=300)

    if st.button(
        "Fetch and suggest terms",
        type="primary",
        icon=":material/sell:",
        key="run_archival",
        help="Starts a new review; decisions from the current one are discarded.",
    ):
        started = time.time()
        with st.spinner("Executing SPARQL query..."):
            records = run_sparql_query(SPARQL_ENDPOINT, query)
        if not records:
            st.session_state.pop("results", None)
            with st.expander("View executed SPARQL query"):
                st.code(query, language="sparql")
            st.warning(
                "No data found. The SPARQL endpoint might be down or the query returned no results."
            )
            return
        start_review(records, query=query, started=started, **options)


def start_review(records, *, query, started, model, top_k, candidates, thinking):
    """Gets suggestions for `records` and stores them as a new review."""
    cache = st.session_state.setdefault("suggest_cache", {})
    what = "your text" if len(records) == 1 else f"{len(records)} records"
    with st.spinner(f"Asking EHRI-CATE ({model}) for subject labels on {what}..."):
        suggestions, errors = suggest_records(
            records,
            model=model,
            top_k=top_k,
            candidates=candidates,
            thinking=thinking,
            cache=cache,
        )

    # A new run starts a fresh review: editor keys include the run id.
    st.session_state["results"] = {
        "run_id": st.session_state.get("results", {}).get("run_id", 0) + 1,
        "query": query,
        "model": model,
        "records": records,
        "suggestions": suggestions,
        "errors": errors,
        "elapsed": time.time() - started,
    }
    st.session_state["review_base"] = {}
    st.session_state["review_ver"] = {}
    st.session_state["reviews"] = {}


def initial_review(record, suggestions):
    existing_ids = {term_id(u) for u in record["existing_terms"]}
    return pd.DataFrame(
        [
            {
                "Decision": PENDING,
                "Term": s["label"],
                "Suggested": s["label"],
                "Rank": s["rank"],
                "Score": s["score"],
                "Already assigned": "✅" if term_id(s["uri"]) in existing_ids else "",
                "Suggested URI": s["uri"],
            }
            for s in suggestions
        ]
    )


def set_pending(record_uri, decision):
    """Bulk action: sets every pending suggestion of a record to `decision`."""
    df = st.session_state["reviews"][record_uri].copy()
    df.loc[df["Decision"] == PENDING, "Decision"] = decision
    st.session_state["review_base"][record_uri] = df
    # A new key remounts the editor with the updated base data.
    st.session_state["review_ver"][record_uri] = (
        st.session_state["review_ver"].get(record_uri, 0) + 1
    )


def render_results(results):
    records, suggestions, errors = (
        results["records"],
        results["suggestions"],
        results["errors"],
    )

    is_free_text = results["query"] is None
    if not is_free_text:
        with st.expander("View executed SPARQL query"):
            st.code(results["query"], language="sparql")
    n_suggestions = sum(len(s) for s in suggestions.values())
    if is_free_text and n_suggestions:
        st.success(
            f"{results['model']} made {n_suggestions} suggestions for your text "
            f"(in {results['elapsed']:.2f}s)."
        )
    elif n_suggestions:
        st.success(
            f"Fetched {len(records)} records; {results['model']} made {n_suggestions} suggestions "
            f"for {len(suggestions)} of them (in {results['elapsed']:.2f}s)."
        )
    if errors:
        if is_free_text:
            st.error(
                next(iter(errors.values())), title="EHRI-CATE could not label your text"
            )
        else:
            with st.expander(
                f":material/warning: {len(errors)} record(s) failed",
                expanded=not suggestions,
            ):
                for uri, msg in errors.items():
                    st.markdown(f"- `{uri}`: {msg}")
    if not n_suggestions:
        if not errors:
            st.warning("No suggestions were returned.")
        return

    term_labels = load_term_labels()
    if not term_labels:
        st.warning(
            "Could not load the EHRI Terms vocabulary; suggestions can only be replaced "
            "by other terms suggested for the same record."
        )

    tab_names = [
        ":material/fact_check: Review",
        ":material/summarize: Review summary & export",
    ]
    if len(suggestions) > 1:  # frequencies say nothing about a single text
        tab_names.append(":material/bar_chart: Term frequency")
    tab_review, tab_summary, *tab_freq = st.tabs(tab_names)

    # The review tab runs first so the summary reflects this run's edits.
    with tab_review:
        render_review(results, term_labels)
    with tab_summary:
        render_summary(records, term_labels)
    for tab in tab_freq:
        with tab:
            labels = pd.Series(
                [s["label"] for recs in suggestions.values() for s in recs]
            )
            st.markdown("### Most suggested terms")
            st.bar_chart(labels.value_counts().head(20))


def render_review(results, term_labels):
    st.caption(
        "Set **Decision** to approve or deny a suggestion. To modify one, pick another EHRI Term "
        "in **Term** and approve it."
    )
    base_state = st.session_state["review_base"]
    versions = st.session_state["review_ver"]
    reviews = st.session_state["reviews"]

    for i, record in enumerate(results["records"]):
        record_suggestions = results["suggestions"].get(record["uri"])
        if not record_suggestions:
            continue
        uri = record["uri"]
        base = base_state.get(uri)
        if base is None:
            base = initial_review(record, record_suggestions)

        # Keep the expander label fixed: a changing label can reset its open state.
        with st.expander(record["title"], expanded=i == 0):
            if uri != FREE_TEXT_URI:
                st.markdown(f"[{uri}]({uri})")
            with st.popover("Text sent to EHRI-CATE"):
                st.write(record["input"])

            options = list(term_labels)
            options += [
                s["label"] for s in record_suggestions if s["label"] not in term_labels
            ]
            edited = st.data_editor(
                base,
                key=f"review-{results['run_id']}-{i}-{versions.get(uri, 0)}",
                hide_index=True,
                width="stretch",
                num_rows="fixed",
                column_order=[
                    "Decision",
                    "Term",
                    "Suggested",
                    "Rank",
                    "Score",
                    "Already assigned",
                ],
                disabled=["Suggested", "Rank", "Score", "Already assigned"],
                column_config={
                    "Decision": st.column_config.SelectboxColumn(
                        options=DECISIONS, required=True, width="small"
                    ),
                    "Term": st.column_config.SelectboxColumn(
                        "Term",
                        options=options,
                        required=True,
                        help="The EHRI Term to assign; change it to modify the suggestion.",
                    ),
                    "Suggested": st.column_config.TextColumn(
                        help="What EHRI-CATE suggested."
                    ),
                    "Score": st.column_config.NumberColumn(
                        format="%.3f", width="small"
                    ),
                    "Rank": st.column_config.NumberColumn(width="small"),
                },
            )
            reviews[uri] = edited

            col1, col2, col3 = st.columns([1, 1, 4])
            col3.caption(
                f"{int((edited['Decision'] != PENDING).sum())}/{len(edited)} reviewed"
            )
            col1.button(
                "Approve all pending",
                key=f"approve-{results['run_id']}-{i}",
                on_click=set_pending,
                args=(uri, APPROVED),
            )
            col2.button(
                "Deny all pending",
                key=f"deny-{results['run_id']}-{i}",
                on_click=set_pending,
                args=(uri, DENIED),
            )

            if record["existing_terms"]:
                suggested_ids = {term_id(s["uri"]) for s in record_suggestions}
                st.markdown(
                    "**EHRI Terms already assigned:** "
                    + ", ".join(
                        f"{'✅' if term_id(u) in suggested_ids else '➖'} [{term_id(u)}]({u})"
                        for u in record["existing_terms"]
                    )
                )
            elif uri != FREE_TEXT_URI:
                st.caption("No EHRI Terms assigned to this record yet.")


def review_rows(records, term_labels):
    """Flattens the current review into one row per suggestion."""
    reviews = st.session_state["reviews"]
    rows = []
    for record in records:
        df = reviews.get(record["uri"])
        if df is None:
            continue
        for row in df.to_dict("records"):
            modified = row["Term"] != row["Suggested"]
            term_uri = (
                term_labels.get(row["Term"]) if modified else row["Suggested URI"]
            )
            rows.append(
                {
                    "Record URI": record["uri"],
                    "Title": record["title"],
                    "Rank": row["Rank"],
                    "Score": row["Score"],
                    "Suggested label": row["Suggested"],
                    "Suggested URI": row["Suggested URI"],
                    "Decision": row["Decision"],
                    "Modified": modified,
                    "Final label": row["Term"],
                    "Final URI": term_uri,
                    "Already assigned": bool(row["Already assigned"]),
                }
            )
    return pd.DataFrame(rows)


def render_summary(records, term_labels):
    df = review_rows(records, term_labels)
    if df.empty:
        st.info("Nothing to review yet.")
        return

    counts = df["Decision"].value_counts()
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Approved", int(counts.get(APPROVED, 0)))
    c2.metric(
        "Modified & approved",
        int((df["Modified"] & (df["Decision"] == APPROVED)).sum()),
    )
    c3.metric("Denied", int(counts.get(DENIED, 0)))
    c4.metric("Pending", int(counts.get(PENDING, 0)))
    st.progress(
        (len(df) - int(counts.get(PENDING, 0))) / len(df), text="Review progress"
    )

    st.subheader("All suggestions")
    st.dataframe(df, width="stretch", hide_index=True)

    approved = (
        df[df["Decision"] == APPROVED][
            ["Record URI", "Title", "Final label", "Final URI", "Modified"]
        ]
        .drop_duplicates(subset=["Record URI", "Final URI"])
        .rename(columns={"Final label": "Term", "Final URI": "Term URI"})
    )
    st.subheader(f"Approved terms ({len(approved)})")
    st.dataframe(approved, width="stretch", hide_index=True)

    col1, col2 = st.columns(2)
    col1.download_button(
        "Download approved terms (CSV)",
        data=approved.to_csv(index=False).encode("utf-8"),
        file_name="ehri_cate_approved_terms.csv",
        mime="text/csv",
        disabled=approved.empty,
    )
    col2.download_button(
        "Download full review (CSV)",
        data=df.to_csv(index=False).encode("utf-8"),
        file_name="ehri_cate_review.csv",
        mime="text/csv",
    )


if __name__ == "__main__":
    main()
