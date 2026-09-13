"""PubMed search for spine surgery papers from major journals."""

import logging
from datetime import datetime, timedelta

from src.config import config
from src.pubmed.client import Paper, PubMedClient

logger = logging.getLogger(__name__)

# Target journals
SPINE_JOURNALS = [
    "Spine",
    "The spine journal",
    "European spine journal",
    "Journal of neurosurgery. Spine",
    "Global spine journal",
    "The Journal of bone and joint surgery. American volume",
]

# PubMed query: all papers from the 6 target journals
SPINE_SEARCH_QUERY = " OR ".join(f'"{j}"[Journal]' for j in SPINE_JOURNALS)


def search_spine_papers(days: int = 7) -> list[Paper]:
    """Search PubMed for spine papers published in the last N days.

    Retrieves papers from the 6 target spine journals using the
    existing PubMedClient infrastructure.
    """
    client = PubMedClient()

    date_from = (datetime.now() - timedelta(days=days)).strftime("%Y/%m/%d")
    date_to = datetime.now().strftime("%Y/%m/%d")

    params = client._build_params(
        db="pubmed",
        term=SPINE_SEARCH_QUERY,
        datetype="pdat",
        mindate=date_from,
        maxdate=date_to,
        retmax=config.pubmed_search_batch,
        retmode="json",
        sort="relevance",
    )

    resp = client._request_with_retry(f"{client.base_url}/esearch.fcgi", params)
    data = resp.json()

    id_list = data.get("esearchresult", {}).get("idlist", [])
    total = data.get("esearchresult", {}).get("count", "0")
    logger.info(f"Spine PubMed search: found {total} papers, retrieved {len(id_list)} PMIDs")

    if not id_list:
        logger.info("No new spine papers found.")
        return []

    papers = client.fetch_details(id_list)
    logger.info(f"Fetched details for {len(papers)} spine papers")
    return papers
