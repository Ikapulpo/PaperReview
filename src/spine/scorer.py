"""Relevance scoring engine for spine surgery papers.

Scores papers against four research interest areas and classifies them.
Papers matching any interest area receive a ★ recommendation.

Interest areas and their sort tags:
  脊椎外科とAI         → [AI]
  脊椎外科手術の適応評価 → [適応]
  脊椎の基礎研究        → [基礎]
  バイオマテリアル       → [材料]
"""

import logging
import re
from dataclasses import dataclass, field

from src.pubmed.client import Paper

logger = logging.getLogger(__name__)


# ── Interest area profiles ────────────────────────────────────────────

INTEREST_AREAS: dict[str, dict] = {
    "脊椎外科とAI": {
        "tag": "AI",
        "keywords": [
            "AI", "machine learning", "deep learning", "neural network",
            "NLP", "LLM", "ChatGPT", "GPT", "BERT", "computer vision",
            "automated", "segmentation", "prediction model", "random forest",
            "XGBoost", "YOLO", "convolutional", "transformer",
            "natural language processing", "navigation", "robotics",
            "robotic-assisted",
        ],
    },
    "脊椎外科手術の適応評価": {
        "tag": "適応",
        "keywords": [
            "surgical indication", "operative criteria", "patient selection",
            "risk stratification", "frailty", "outcome prediction",
            "cost-effectiveness", "MCID", "treatment algorithm",
            "decision-making", "adjacent segment disease", "reoperation",
            "natural history", "nonoperative", "conservative treatment",
            "coverage policy", "insurance",
        ],
    },
    "脊椎の基礎研究": {
        "tag": "基礎",
        "keywords": [
            "disc degeneration", "intervertebral disc", "nucleus pulposus",
            "annulus fibrosus", "notochordal", "chondrocyte",
            "neural tissue", "spinal cord injury", "nerve root",
            "dorsal root ganglion", "osteoimmunology", "bone metabolism",
            "osteoclast", "osteoblast", "RANKL", "Wnt", "BMP",
            "stem cell", "mesenchymal", "cartilage endplate",
            "inflammatory cytokine", "biomechanical testing",
        ],
    },
    "バイオマテリアル": {
        "tag": "材料",
        "keywords": [
            "biomaterial", "scaffold", "hydrogel", "bone graft substitute",
            "ceramic", "titanium", "PEEK", "biocompatible",
            "tissue engineering", "3D printing", "additive manufacturing",
            "biodegradable", "polymer", "growth factor delivery",
            "bone cement", "PMMA", "calcium phosphate", "hydroxyapatite",
            "interbody cage", "implant surface",
        ],
    },
}


# ── Scored article result ─────────────────────────────────────────────

@dataclass
class SpineScoredArticle:
    """Scoring result for a spine paper."""
    paper: Paper
    total_score: float = 0.0
    area_scores: dict[str, float] = field(default_factory=dict)
    matched_areas: list[str] = field(default_factory=list)
    is_starred: bool = False

    @property
    def primary_area(self) -> str:
        if not self.area_scores:
            return ""
        return max(self.area_scores, key=self.area_scores.get)

    @property
    def primary_tag(self) -> str:
        area = self.primary_area
        if area and area in INTEREST_AREAS:
            return INTEREST_AREAS[area]["tag"]
        return ""

    @property
    def area_tags(self) -> list[str]:
        return [
            INTEREST_AREAS[a]["tag"]
            for a in self.matched_areas
            if a in INTEREST_AREAS
        ]


# ── Scorer ────────────────────────────────────────────────────────────

def _text_contains(text: str, keyword: str) -> bool:
    return bool(re.search(re.escape(keyword), text, re.IGNORECASE))


def _build_searchable_text(paper: Paper) -> str:
    return " ".join([
        paper.title, paper.abstract,
        " ".join(paper.keywords), " ".join(paper.mesh_terms),
    ])


class SpineScorer:

    TITLE_MULTIPLIER = 2.0
    MATCH_THRESHOLD = 0.10  # minimum to assign an interest area

    def score_paper(self, paper: Paper) -> SpineScoredArticle:
        result = SpineScoredArticle(paper=paper)
        full_text = _build_searchable_text(paper)

        for area_name, profile in INTEREST_AREAS.items():
            score = self._score_area(paper, full_text, profile["keywords"])
            result.area_scores[area_name] = score
            if score >= self.MATCH_THRESHOLD:
                result.matched_areas.append(area_name)

        result.total_score = (
            max(result.area_scores.values()) if result.area_scores else 0.0
        )
        result.is_starred = len(result.matched_areas) > 0
        return result

    def _score_area(
        self, paper: Paper, full_text: str, keywords: list[str],
    ) -> float:
        score = 0.0
        for kw in keywords:
            if _text_contains(full_text, kw):
                mult = (
                    self.TITLE_MULTIPLIER
                    if _text_contains(paper.title, kw)
                    else 1.0
                )
                score += 0.15 * mult
        return min(score, 1.0)

    def score_and_rank(self, papers: list[Paper]) -> list[SpineScoredArticle]:
        scored = [self.score_paper(p) for p in papers]
        scored.sort(key=lambda x: x.total_score, reverse=True)
        if scored:
            starred = sum(1 for s in scored if s.is_starred)
            logger.info(
                f"Scored {len(scored)} papers. "
                f"★ {starred}件 / 関心領域外 {len(scored) - starred}件. "
                f"Top score: {scored[0].total_score:.2f}"
            )
        return scored
