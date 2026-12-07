"""
Retrieval layer: given an applicant's profile narrative and scenario, finds
the most similar historically resolved explanation cases. Same contract as
PaymentGuard and DesignGuard: cite real precedent or explicitly flag that
none was found.
"""
import os
import sqlite3
import pandas as pd
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "creditclarity.db")
SIMILARITY_THRESHOLD = 0.12


class PrecedentRetriever:
    def __init__(self, db_path=DB_PATH):
        conn = sqlite3.connect(db_path)
        self.cases = pd.read_sql_query("SELECT * FROM resolved_cases", conn)
        conn.close()

        self.vectorizer = TfidfVectorizer(stop_words="english", max_features=500)
        self._matrix = self.vectorizer.fit_transform(self.cases["designer_note"])

    def retrieve(self, note, scenario, group_bucket, top_k=3):
        query_vec = self.vectorizer.transform([note])
        sims = cosine_similarity(query_vec, self._matrix)[0]

        candidates = self.cases.copy()
        candidates["similarity"] = sims
        candidates.loc[candidates["scenario"] == scenario, "similarity"] += 0.20
        candidates["similarity"] = candidates["similarity"].clip(upper=1.0)

        top = candidates.sort_values("similarity", ascending=False).head(top_k)
        top = top[top["similarity"] >= SIMILARITY_THRESHOLD]

        if top.empty:
            return []

        return [
            {
                "case_id": row["case_id"],
                "similarity": round(float(row["similarity"]), 3),
                "resolution_type": row["resolution_type"],
                "resolution_notes": row["resolution_notes"],
            }
            for _, row in top.iterrows()
        ]
