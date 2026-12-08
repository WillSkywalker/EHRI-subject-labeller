from SPARQLWrapper import SPARQLWrapper, JSON
import streamlit as st

SPARQL_ENDPOINT = "https://lod.ehri-project-test.eu/sparql"
EHRI_TERMS_PREFIX = "http://lod.ehri-project-test.eu/vocabularies/ehri-terms/"

PREFIXES = """PREFIX rico: <https://www.ica.org/standards/RiC/ontology#>
PREFIX ehri: <http://lod.ehri-project-test.eu/ontology#>
PREFIX ehri_countries: <http://lod.ehri-project-test.eu/countries/>
PREFIX ehri_terms: <http://lod.ehri-project-test.eu/vocabularies/ehri-terms/>
"""


def build_query(country_uris=(), keywords="", limit=25, lang="en"):
    """Builds the record query.

    Returns ?record ?recordLabel ?text plus the optional ?bio, ?arch (the other
    fields EHRI-CATE was evaluated on) and ?subjects (EHRI Terms already
    assigned, space-separated).
    """
    lang_filter = (lambda var: f'FILTER(lang({var}) = "{lang}")') if lang else (lambda var: "")

    # Inner query picks the records (and applies LIMIT) before the optional
    # fields are joined and grouped; grouping first scans the whole graph.
    where = [
        "?record a ehri:RecordSet ;",
        "    rico:title ?label ;",
        "    rico:scopeAndContent ?scope .",
        lang_filter("?scope"),
    ]

    if country_uris:
        # Path: Record -> Holder -> Location -> (contained by)* -> Country
        where += [
            "?record rico:hasOrHadHolder ?holder .",
            "?holder rico:agentHasOrHadLocation ?loc .",
            "?loc rico:isOrWasContainedBy* ?country .",
            f"FILTER(?country IN ({', '.join(f'<{u}>' for u in country_uris)}))",
        ]

    if keywords:
        safe_kw = keywords.lower().replace("\\", "\\\\").replace('"', '\\"')
        where.append(
            f'FILTER(CONTAINS(LCASE(STR(?scope)), "{safe_kw}") '
            f'|| CONTAINS(LCASE(STR(?label)), "{safe_kw}"))'
        )

    inner = "\n        ".join(w for w in where if w)
    return f"""{PREFIXES}
SELECT ?record
    (SAMPLE(?label) AS ?recordLabel)
    (SAMPLE(?scope) AS ?text)
    (SAMPLE(?b) AS ?bio)
    (SAMPLE(?a) AS ?arch)
    (GROUP_CONCAT(DISTINCT STR(?subj); separator=" ") AS ?subjects)
WHERE {{
    {{
        SELECT DISTINCT ?record WHERE {{
        {inner}
        }}
        LIMIT {int(limit)}
    }}
    ?record rico:title ?label ;
        rico:scopeAndContent ?scope .
    {lang_filter("?scope")}
    OPTIONAL {{ ?record ehri:biographicalHistory ?b . {lang_filter("?b")} }}
    OPTIONAL {{ ?record ehri:archivalHistory ?a . {lang_filter("?a")} }}
    OPTIONAL {{ ?record rico:hasOrHadSubject ?subj .
        FILTER(STRSTARTS(STR(?subj), "{EHRI_TERMS_PREFIX}")) }}
}}
GROUP BY ?record
"""


DEFAULT_QUERY = build_query()


@st.cache_data(ttl=3600)
def fetch_options(query):
    """Helper to fetch options for dropdowns."""
    sparql = SPARQLWrapper(SPARQL_ENDPOINT)
    sparql.setQuery(query)
    sparql.setReturnFormat(JSON)
    try:
        results = sparql.query().convert()
        options = {}
        for result in results["results"]["bindings"]:
            uri = result["s"]["value"]
            name = result.get("name", {}).get("value", uri.split("/")[-1])
            options[name] = uri
        return options
    except Exception:
        return {}


def get_countries():
    query = """
    PREFIX rico: <https://www.ica.org/standards/RiC/ontology#>
    SELECT DISTINCT ?s ?name
    WHERE {
      ?s rico:name ?name .
      FILTER(STRSTARTS(STR(?s), "http://lod.ehri-project-test.eu/countries/"))
    }
    ORDER BY ?name
    """
    return fetch_options(query)


def build_input(title, bio, arch, text):
    """EHRI-CATE's input recipe: name, biographical history, archival history,
    scope and content, joined by blank lines, missing fields omitted."""
    return "\n\n".join(part.strip() for part in (title, bio, arch, text) if part and part.strip())


@st.cache_data(ttl=3600)
def run_sparql_query(endpoint, query):
    sparql = SPARQLWrapper(endpoint)
    sparql.setQuery(query)
    sparql.setReturnFormat(JSON)

    try:
        results = sparql.query().convert()
    except Exception as e:
        st.error(f"Error querying SPARQL endpoint: {e}")
        return []

    records = []
    for result in results["results"]["bindings"]:
        def value(var, default=""):
            return result.get(var, {}).get("value", default)

        text = value("text")
        if not text:  # Only keep records with a description to label
            continue
        title = value("recordLabel", "No Title")
        bio, arch = value("bio"), value("arch")
        records.append({
            "title": title,
            "uri": value("record", "No URI"),
            "text": text,
            "input": build_input(title if title != "No Title" else "", bio, arch, text),
            "existing_terms": value("subjects").split(),
        })
    return records
