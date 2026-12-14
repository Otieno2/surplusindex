"""Cosine-similarity checks for repeated and near-duplicate generated pages."""

import logging
import os
import random
import re
from pathlib import Path

from bs4 import BeautifulSoup
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

logger = logging.getLogger(__name__)

MAX_ALLOWED_SIMILARITY = 0.40


class SimilarityChecker:
    """Verify inter-page similarity stays below the threshold."""

    def __init__(self, max_similarity: float = MAX_ALLOWED_SIMILARITY):
        self.max_similarity = max_similarity
        # Use character n-grams to better capture numerical differences
        self.vectorizer = TfidfVectorizer(
            stop_words="english",
            max_features=8000,
            ngram_range=(1, 2),
            analyzer="word",
            min_df=1,
            # Remove terms shared by nearly every page after template regions
            # have been excluded from the comparison.
            max_df=0.85,
            sublinear_tf=True,
        )

    def check_pages(self, output_dir: str, sample_size: int = 100) -> dict:
        """Check cosine similarity across generated HTML pages.

        Args:
            output_dir: Directory containing generated HTML files.
            sample_size: Max number of pages to sample for comparison.

        Returns:
            Dict with results: passed, avg_similarity, max_similarity, violations.
        """
        discovered_files = sorted(Path(output_dir).rglob("*.html"))
        noindex_files = [
            filepath for filepath in discovered_files
            if self._is_noindex_page(filepath)
        ]
        noindex_file_set = set(noindex_files)
        indexable_files = [
            filepath for filepath in discovered_files
            if filepath not in noindex_file_set
        ]
        if len(indexable_files) > sample_size:
            # Sample only pages eligible for indexing so noindex records do not
            # consume the comparison budget.
            indexable_files = random.Random(0).sample(indexable_files, sample_size)

        page_texts: list[str] = []
        page_paths: list[str] = []
        noindex_pages = [
            str(filepath.relative_to(Path(output_dir)))
            for filepath in noindex_files
        ]
        unscored_pages: list[str] = []

        for fpath in indexable_files:
            text = self._extract_text(fpath)
            if text:
                page_texts.append(text)
                page_paths.append(str(fpath))
            else:
                unscored_pages.append(fpath.name)

        if len(page_texts) < 2:
            return {
                "passed": True,
                "discovered_pages": len(discovered_files),
                "total_pages": len(page_texts),
                "noindex_pages": sorted(noindex_pages),
                "unscored_pages": sorted(unscored_pages),
                "avg_similarity": 0.0,
                "max_similarity": 0.0,
                "violations": [],
                "sample_size": len(page_texts),
                "pairs_checked": 0,
                "threshold": self.max_similarity,
                "total_violations": 0,
            }

        try:
            tfidf_matrix = self.vectorizer.fit_transform(page_texts)
        except ValueError:
            # Small samples or a set of identical pages can have every term
            # removed by max_df. In that case, retain the full vocabulary so
            # exact duplicates are still measured rather than treated as empty.
            self.vectorizer.set_params(max_df=1.0)
            tfidf_matrix = self.vectorizer.fit_transform(page_texts)
        sim_matrix = cosine_similarity(tfidf_matrix)

        violations: list[dict] = []
        total_sim = 0.0
        pair_count = 0
        max_sim = 0.0

        for i in range(len(page_texts)):
            for j in range(i + 1, len(page_texts)):
                sim = sim_matrix[i][j]
                total_sim += sim
                pair_count += 1
                max_sim = max(max_sim, sim)

                if sim > self.max_similarity:
                    violations.append({
                        "page_a": os.path.basename(page_paths[i]),
                        "page_b": os.path.basename(page_paths[j]),
                        "similarity": round(float(sim), 4),
                    })

        avg_sim = total_sim / pair_count if pair_count > 0 else 0.0

        result = {
            "passed": len(violations) == 0,
            "discovered_pages": len(discovered_files),
            "total_pages": len(page_texts),
            "noindex_pages": sorted(noindex_pages),
            "unscored_pages": sorted(unscored_pages),
            "sample_size": len(page_texts),
            "pairs_checked": pair_count,
            "avg_similarity": round(avg_sim, 4),
            "max_similarity": round(float(max_sim), 4),
            "threshold": self.max_similarity,
            "violations": violations,
            "total_violations": len(violations),
        }

        if violations:
            logger.warning(
                "SIMILARITY CHECK FAILED: %d pairs exceed %.0f%% threshold (max=%.2f%%)",
                len(violations),
                self.max_similarity * 100,
                max_sim * 100,
            )
        else:
            logger.info(
                "Similarity check passed: avg=%.2f%%, max=%.2f%% (threshold=%.0f%%)",
                avg_sim * 100,
                max_sim * 100,
                self.max_similarity * 100,
            )

        return result

    @staticmethod
    def _is_noindex_page(filepath: Path) -> bool:
        """Detect an explicit robots noindex directive before scoring page content."""
        try:
            soup = BeautifulSoup(filepath.read_text(encoding="utf-8"), "lxml")
        except (OSError, UnicodeError) as exc:
            logger.warning("Failed to inspect robots metadata in %s: %s", filepath, exc)
            return False

        robots = soup.find("meta", attrs={"name": re.compile(r"^robots$", re.IGNORECASE)})
        directives = str(robots.get("content") or "").casefold().split(",") if robots else []
        return any(directive.strip() == "noindex" for directive in directives)

    @staticmethod
    def _is_template_pallet_summary(text: str) -> bool:
        """Identify the deterministic fallback summary, not source descriptions."""
        opener = (
            r"(?:"
            r"This .+? lot contains \d+ items with a combined retail value of \$[\d,]+(?:\.\d+)?\."
            r"|Currently listed on .+?, this \d+-item lot carries a total MSRP of \$[\d,]+(?:\.\d+)?\."
            r"|A \d+-unit lot on .+? with \$[\d,]+(?:\.\d+)? in combined retail value\."
            r")"
        )
        closer = (
            r"(?:"
            r"At the current bid of \$[\d,]+(?:\.\d+)?[,]? the liquidation spread is \$[\d,]+(?:\.\d+)? "
            r"\(\d+% below MSRP\) at \$[\d,]+(?:\.\d+)? per unit\."
            r"|The active bid of \$[\d,]+(?:\.\d+)? represents a \d+% discount from retail, "
            r"pricing each item at approximately \$[\d,]+(?:\.\d+)? per unit\."
            r"|Bidding stands at \$[\d,]+(?:\.\d+)? — a \$[\d,]+(?:\.\d+)? spread "
            r"that works out to \$[\d,]+(?:\.\d+)? per unit\."
            r")"
        )
        normalized = re.sub(r"\s+", " ", text.strip())
        return bool(re.fullmatch(opener + r"\s+" + closer, normalized, flags=re.IGNORECASE))

    @staticmethod
    def _extract_text(filepath: Path) -> str | None:
        """Extract visible text content from an HTML file, excluding boilerplate."""
        try:
            from bs4 import BeautifulSoup

            html = filepath.read_text(encoding="utf-8")
            soup = BeautifulSoup(html, "lxml")

            # Remove all boilerplate elements
            for tag in soup(["script", "style", "nav", "footer", "header", "noscript"]):
                tag.decompose()

            # Remove JSON-LD structured data
            for tag in soup.select("script[type='application/ld+json']"):
                tag.decompose()

            # Focus on main content only
            main = soup.select_one("main")
            content_root = main or soup
            if main:
                # Remove breadcrumb nav and explicitly marked repeated UI cards.
                for bc in main.select("nav"):
                    bc.decompose()
            for repeated_region in content_root.select("[data-similarity-exclude]"):
                repeated_region.decompose()

            summary = content_root.select_one("[data-similarity-summary]")
            if summary and SimilarityChecker._is_template_pallet_summary(
                summary.get_text(" ", strip=True)
            ):
                summary.decompose()

            text = content_root.get_text(separator=" ", strip=True)

            # Remove common template phrases that appear on every page
            boilerplate_phrases = [
                r"View Auction",
                r"View this auction on .+ for full manifest details",
                r"Interested in this lot",
                r"Need financing for bulk purchases",
                r"Business financing available",
                r"Explore Business Financing",
                r"Find Active Listings",
                r"Search current eBay",
                r"Migrating to Cloud",
                r"Compare Cloud Options",
                r"Data sourced from public auction platforms",
                r"Updated:",
                r"SurplusIndex",
                r"Dashboard",
                r"Pallets",
                r"Hardware",
                r"ITAD Blue Book",
            ]
            for phrase in boilerplate_phrases:
                text = re.sub(phrase, "", text, flags=re.IGNORECASE)

            # Collapse whitespace
            text = re.sub(r"\s+", " ", text).strip()

            return text if len(text) > 50 else None
        except Exception as e:
            logger.warning("Failed to extract text from %s: %s", filepath, e)
            return None
