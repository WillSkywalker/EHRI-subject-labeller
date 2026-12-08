"""EHRI Terms vocabulary labels, used to pick a replacement when modifying a suggestion."""

import rdflib
import requests
import streamlit as st
from rdflib.namespace import SKOS

from cate_client import config

DEFAULT_VOCAB_URL = "https://portal.ehri-project.eu/vocabularies/ehri_terms/export?format=TTL"
VOCAB_URL = config.get("vocab_url") or DEFAULT_VOCAB_URL


@st.cache_resource(ttl=86400, show_spinner="Loading the EHRI Terms vocabulary...")
def load_term_labels(lang: str = "en") -> dict[str, str]:
    """Maps label -> URI for every EHRI Terms concept (same URIs CATE returns).

    Returns {} if the vocabulary can't be fetched; the caller then only offers
    the suggested terms as replacements.
    """
    try:
        resp = requests.get(VOCAB_URL, timeout=60)
        resp.raise_for_status()
        graph = rdflib.Graph()
        graph.parse(data=resp.text, format="turtle")
    except Exception:
        return {}

    labels: dict[str, str] = {}
    for concept, label in graph.subject_objects(SKOS.prefLabel):
        if getattr(label, "language", None) == lang:
            name = str(label)
            # Disambiguate in the unlikely case two concepts share a label.
            if name in labels and labels[name] != str(concept):
                name = f"{name} ({str(concept).rsplit('/', 1)[-1]})"
            labels[name] = str(concept)
    return dict(sorted(labels.items(), key=lambda kv: kv[0].casefold()))
