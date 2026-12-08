# EHRI-NER: EHRI-CATE Subject Labeller

This Streamlit application sends descriptions to the [EHRI-CATE](https://github.com/WillSkywalker/EHRI-CATE) web API, which uses an LLM to suggest subject labels from the [EHRI Terms](https://portal.ehri-project.eu/vocabularies/ehri_terms) vocabulary, for review by a cataloguer. By default you paste your own text. Alternatively, you can fetch archival descriptions from the EHRI (European Holocaust Research Infrastructure) Knowledge Graph, where suggestions are shown next to the terms already assigned.

## Features

*   **Free text** (default): paste any description, with an optional title.
*   **EHRI archival descriptions**: query the Knowledge Graph by country, keyword and description language, or write your own SPARQL query.
*   **EHRI-CATE integration**: choose a model from CATE's `GET /models`, and set `top_k`, the candidate set (`in-use` / `full`) and reasoning for `POST /suggest`.
*   **Human review**: approve, deny or modify each suggestion (swap it for any EHRI Term), with bulk approve/deny per record. Suggestions are shown with scores and compared with the EHRI Terms already assigned.
*   **Export**: download the approved terms per record, or the full review (every suggestion, decision and final term), as CSV.

## Installation

1.  **Clone the repository**:
    ```bash
    git clone <repository-url>
    cd EHRI-NER
    ```

2.  **Install dependencies** with [uv](https://docs.astral.sh/uv/) (it also installs Python 3.12 if needed):
    ```bash
    uv sync
    ```

3.  **Get an EHRI-CATE API**: either point at a deployed instance, or run one locally (needs an `LLM4SSH_API_KEY` in CATE's `.env`):
    ```bash
    git clone https://github.com/WillSkywalker/EHRI-CATE && cd EHRI-CATE
    uv sync --no-group baselines
    uv run python main.py        # serves on http://127.0.0.1:8000
    ```

4.  **Configure**:
    ```bash
    cp config.yaml.example config.yaml
    ```
    Set `cate_api_url`, and `cate_username` / `cate_password` if the deployment uses basic auth. No LLM key is needed in this app; it lives on the CATE server.

## Usage

1.  **Run the Streamlit app**:
    ```bash
    uv run streamlit run dashboard.py
    ```

2.  **Interact with the App**:
    *   **Model / top_k / Candidate terms / Thinking**: options passed to CATE's `/suggest`.
    *   **Input**: choose **Free text** (default) and click **Suggest terms**. Or choose **EHRI archival descriptions**, set up a query with the structured builder or raw SPARQL, and click **Fetch and suggest terms**. Repeated runs with the same text and options reuse earlier answers in the session. Each run starts a fresh review.
    *   **Review**: for each record, set **Decision** to Approved or Denied. To modify a suggestion, pick another term in **Term** and approve it. The original suggestion stays visible.
    *   **Review Summary & Export**: track progress and download the results. Decisions last for the browser session only, so export before closing the tab.

The replacement-term list comes from the EHRI Portal's vocabulary export. To use another copy, set `vocab_url` in `config.yaml`.

The text sent to CATE follows the input recipe CATE was evaluated on: title, biographical history, archival history and scope and content, joined by blank lines.

## Example SPARQL Query

Raw queries must return `?record`, `?recordLabel` and `?text`. They can also return `?bio`, `?arch` and `?subjects` (space-separated EHRI Terms URIs already assigned).

```sparql
PREFIX rico: <https://www.ica.org/standards/RiC/ontology#>
PREFIX ehri: <http://lod.ehri-project-test.eu/ontology#>

SELECT ?record
    (SAMPLE(?label) AS ?recordLabel)
    (SAMPLE(?scope) AS ?text)
    (SAMPLE(?b) AS ?bio)
    (SAMPLE(?a) AS ?arch)
    (GROUP_CONCAT(DISTINCT STR(?subj); separator=" ") AS ?subjects)
WHERE {
    {
        SELECT DISTINCT ?record WHERE {
            ?record a ehri:RecordSet ; rico:scopeAndContent ?s .
            FILTER(lang(?s) = "en")
        }
        LIMIT 10
    }
    ?record rico:title ?label ; rico:scopeAndContent ?scope .
    FILTER(lang(?scope) = "en")
    OPTIONAL { ?record ehri:biographicalHistory ?b . FILTER(lang(?b) = "en") }
    OPTIONAL { ?record ehri:archivalHistory ?a . FILTER(lang(?a) = "en") }
    OPTIONAL { ?record rico:hasOrHadSubject ?subj .
        FILTER(STRSTARTS(STR(?subj), "http://lod.ehri-project-test.eu/vocabularies/ehri-terms/")) }
}
GROUP BY ?record
```
