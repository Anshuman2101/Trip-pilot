"""Keyword side of the search: English words reduced to their stems, ranked with BM25."""

import math
import re
from collections import Counter
from collections.abc import Sequence

import numpy as np
import snowballstemmer

_WORD = re.compile(r"[a-z0-9]+")
_STEMMER = snowballstemmer.stemmer("english")
STOPWORDS = frozenset(
    [
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "been",
        "but",
        "by",
        "can",
        "could",
        "do",
        "does",
        "for",
        "from",
        "had",
        "has",
        "have",
        "how",
        "i",
        "if",
        "in",
        "into",
        "is",
        "it",
        "its",
        "me",
        "my",
        "no",
        "not",
        "of",
        "on",
        "or",
        "our",
        "so",
        "than",
        "that",
        "the",
        "their",
        "them",
        "then",
        "there",
        "these",
        "they",
        "this",
        "to",
        "up",
        "was",
        "we",
        "what",
        "when",
        "where",
        "which",
        "who",
        "will",
        "with",
        "would",
        "you",
        "your",
    ]
)


def keywords(text: str) -> list[str]:
    """Lower-case words without stopwords; also the safe input for a PostgreSQL tsquery."""
    return [word for word in _WORD.findall(text.lower()) if word not in STOPWORDS]


def terms(text: str) -> list[str]:
    """Stems, e.g. 'refundable', 'refunds' and 'refunded' all become 'refund'."""
    return _STEMMER.stemWords(keywords(text))


class BM25:
    """Okapi BM25: rare words count more, repeated words count less and less, long texts less."""

    def __init__(self, documents: Sequence[list[str]], k1: float = 1.5, b: float = 0.75) -> None:
        self._counts = [Counter(document) for document in documents]
        self._lengths = np.array([len(document) for document in documents], dtype=np.float64)
        self._average_length = float(self._lengths.mean()) if documents else 1.0
        document_frequency = Counter(term for document in documents for term in set(document))
        n = len(documents)
        self._idf = {
            term: math.log(1 + (n - count + 0.5) / (count + 0.5))
            for term, count in document_frequency.items()
        }
        self._k1, self._b = k1, b

    def scores(self, query_terms: Sequence[str]) -> np.ndarray:
        scores = np.zeros(len(self._counts))
        length_norm = 1 - self._b + self._b * self._lengths / self._average_length
        for term in set(query_terms):
            if term not in self._idf:
                continue
            frequency = np.array([counts[term] for counts in self._counts], dtype=np.float64)
            scores += (
                self._idf[term] * frequency * (self._k1 + 1) / (frequency + self._k1 * length_norm)
            )
        return scores
