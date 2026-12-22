"""Read the resume PDF and score how well a job matches it."""
from __future__ import annotations

import re
from functools import lru_cache

from pypdf import PdfReader
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

# Skills recruiters actually filter on for fresher CS roles. Multi-word first so they match before parts.
SKILLS = [
    "machine learning", "deep learning", "computer vision", "natural language processing", "data structures",
    "operating systems", "computer networks", "object oriented", "system design", "rest api", "spring boot",
    "node.js", "react native", "next.js", "scikit-learn", "power bi", "google cloud", "signal processing",
    "python", "java", "c++", "c#", "javascript", "typescript", "golang", "go", "rust", "kotlin", "swift", "sql",
    "mysql", "postgresql", "mongodb", "redis", "react", "angular", "vue", "django", "flask", "fastapi", "spring",
    "express", "html", "css", "tailwind", "pytorch", "tensorflow", "keras", "pandas", "numpy", "opencv",
    "nlp", "llm", "transformers", "langchain", "rag", "gnn", "eeg", "matlab", "r", "tableau", "excel",
    "aws", "azure", "gcp", "docker", "kubernetes", "linux", "git", "ci/cd", "jenkins", "terraform",
    "kafka", "spark", "hadoop", "airflow", "graphql", "microservices", "dsa", "algorithms", "oop",
    "android", "flutter", "firebase", "selenium", "playwright", "unit testing", "agile", "dbms",
]


def _skill_pattern(skill: str) -> re.Pattern:
    esc = re.escape(skill)
    return re.compile(rf"(?<![a-z0-9+#]){esc}(?![a-z0-9+#])", re.I)


_PATTERNS = {s: _skill_pattern(s) for s in SKILLS}


def skills_in(text: str) -> set[str]:
    found = {s for s, p in _PATTERNS.items() if p.search(text or "")}
    # "r" and "go" are too ambiguous unless written like a language list item
    for amb in ("r", "go"):
        if amb in found and not re.search(rf"(?:,|\||/|•)\s*{amb}\s*(?:,|\||/|\n|$)", text or "", re.I | re.M):
            found.discard(amb)
    return found


@lru_cache(maxsize=4)
def read_resume(path: str) -> str:
    reader = PdfReader(path)
    text = "\n".join(page.extract_text() or "" for page in reader.pages)
    if len(text.strip()) < 100:
        raise ValueError(f"Could not read text from {path}. Export the resume as a text-based PDF (not a scan).")
    return text


def score(job_text: str, resume_text: str) -> tuple[float, list[str]]:
    """0..1 match score and the skills the job wants that the resume has."""
    job_sk = skills_in(job_text)
    res_sk = skills_in(resume_text)
    overlap = sorted(job_sk & res_sk)
    skill_part = len(overlap) / len(job_sk) if job_sk else 0.5
    try:
        vec = TfidfVectorizer(stop_words="english", ngram_range=(1, 2), sublinear_tf=True)
        m = vec.fit_transform([job_text or " ", resume_text or " "])
        text_part = float(cosine_similarity(m[0], m[1])[0, 0])
    except ValueError:
        text_part = 0.0
    # cosine between a JD and a resume rarely exceeds ~0.35; rescale so it is comparable to skill_part
    text_part = min(text_part / 0.35, 1.0)
    return round(0.65 * skill_part + 0.35 * text_part, 3), overlap
