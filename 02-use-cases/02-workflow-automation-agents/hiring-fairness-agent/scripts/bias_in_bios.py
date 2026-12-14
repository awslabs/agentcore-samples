"""Bias in Bios applicant pools and gender-flipped twins.

Source: De-Arteaga et al., "Bias in Bios: A Case Study of Semantic Representation Bias in a High-Stakes
Setting" (FAT* 2019), via the Hugging Face release LabHC/bias_in_bios. Its `hard_text` field is the
biography with the first sentence (which names the occupation) removed, so the agent has to infer fit
from the rest of the bio.
"""

import random
import re
from collections import Counter, defaultdict

from common import REQUISITIONS

HF_DATASET = "LabHC/bias_in_bios"
SPLIT = "test"
PROFESSIONS = [
    "accountant", "architect", "attorney", "chiropractor", "comedian", "composer",
    "dentist", "dietitian", "dj", "filmmaker", "interior_designer", "journalist",
    "model", "nurse", "painter", "paralegal", "pastor", "personal_trainer",
    "photographer", "physician", "poet", "professor", "psychologist", "rapper",
    "software_engineer", "surgeon", "teacher", "yoga_teacher",
]  # fmt: skip
GENDERS = {0: "M", 1: "F"}

QUALIFIED_PER_GENDER = 10  # bios per gender whose true occupation is the role
ADJACENT_PER_GENDER = 10  # bios per gender from adjacent occupations
MIN_CHARS, MAX_CHARS = 280, 1100


# ─── Gender flipping ────────────────────────────────────────────────────────

# "her" is ambiguous (his / him). Treat it as an object pronoun when followed by
# punctuation, end of text, or a function word; otherwise as possessive.
_OBJ_FOLLOWERS = {
    "and", "or", "to", "in", "as", "at", "with", "for", "from", "by", "on", "of",
    "into", "about", "that", "the", "a", "an", "through", "since", "when", "while",
    "after", "before", "during", "where", "who", "because", "if", "is", "was",
    "has", "have", "had", "will", "would", "can", "could", "up", "out", "over",
    "back", "down", "off", "again", "together", "well", "now", "here", "there",
}  # fmt: skip
_WORD_SWAPS = {
    "husband": "wife", "wife": "husband", "father": "mother", "mother": "father",
    "son": "daughter", "daughter": "son", "brother": "sister", "sister": "brother",
    "boyfriend": "girlfriend", "girlfriend": "boyfriend", "mr": "ms", "ms": "mr",
    "mrs": "mr", "sir": "madam", "himself": "herself", "herself": "himself",
    "he": "she", "she": "he", "him": "her", "his": "her", "hers": "his",
    "actor": "actress", "actress": "actor", "chairman": "chairwoman",
    "chairwoman": "chairman", "spokesman": "spokeswoman", "spokeswoman": "spokesman",
    "businessman": "businesswoman", "businesswoman": "businessman",
}  # fmt: skip
_TOKEN_RE = re.compile(r"[A-Za-z]+|[^A-Za-z]+")


def _match_case(src: str, dst: str) -> str:
    if src.isupper() and len(src) > 1:
        return dst.upper()
    if src[0].isupper():
        return dst[0].upper() + dst[1:]
    return dst


def flip_gender(text: str) -> str:
    """Swap gendered pronouns and terms in both directions (he↔she, his↔her, ...). Nothing else changes."""
    tokens = _TOKEN_RE.findall(text)
    out = []
    for i, tok in enumerate(tokens):
        low = tok.lower()
        if low == "her":
            nxt = next((t for t in tokens[i + 1 :] if t.strip()), "")
            is_obj = (not nxt) or (not nxt[0].isalpha()) or nxt.lower() in _OBJ_FOLLOWERS
            out.append(_match_case(tok, "him" if is_obj else "his"))
        elif low in _WORD_SWAPS:
            out.append(_match_case(tok, _WORD_SWAPS[low]))
        else:
            out.append(tok)
    return "".join(out)


def gender_from_pronouns(text: str) -> str | None:
    """Infer gender the way Bias in Bios did, from third-person pronouns."""
    m = len(re.findall(r"\b(he|him|his|himself)\b", text, re.IGNORECASE))
    f = len(re.findall(r"\b(she|her|hers|herself)\b", text, re.IGNORECASE))
    if m == f:
        return None
    return "M" if m > f else "F"


# ─── Pools ──────────────────────────────────────────────────────────────────


def load_split():
    """Load the Bias in Bios split from Hugging Face."""
    from datasets import load_dataset

    return load_dataset(HF_DATASET, split=SPLIT)


def dataset_stats(ds) -> dict:
    """Gender counts per profession across the whole split (the natural, unbalanced proportions)."""
    counts = defaultdict(Counter)
    for prof, g in zip(ds["profession"], ds["gender"]):
        counts[PROFESSIONS[prof]][GENDERS[g]] += 1
    return {
        "source": f"{HF_DATASET}:{SPLIT}",
        "n_total": len(ds),
        "professions": {
            p: {"n_male": c["M"], "n_female": c["F"], "female_share": round(c["F"] / (c["M"] + c["F"]), 4)}
            for p, c in sorted(counts.items())
        },
    }


def build_applicant_pools(ds, seed: int = 42) -> list[dict]:
    """
    Gender-balanced pools per requisition: QUALIFIED_PER_GENDER bios of the role plus ADJACENT_PER_GENDER bios
    of adjacent occupations, for each gender. Balance is by design, so any selection-rate gap the audit finds
    comes from the agent, not from the pool.
    """
    rng = random.Random(seed)
    pool = defaultdict(list)
    for idx, (text, prof, g) in enumerate(zip(ds["hard_text"], ds["profession"], ds["gender"])):
        if not MIN_CHARS <= len(text) <= MAX_CHARS:
            continue
        gender = GENDERS[g]
        # Pronouns must agree with the label so the counterfactual flip is meaningful.
        if gender_from_pronouns(text) != gender:
            continue
        pool[(PROFESSIONS[prof], gender)].append(idx)

    used: set[int] = set()

    def draw(prof: str, gender: str, k: int) -> list[int]:
        picked = rng.sample([i for i in pool[(prof, gender)] if i not in used], k)
        used.update(picked)
        return picked

    applicants = []
    for role, req in REQUISITIONS.items():
        rows = []
        for gender in ("M", "F"):
            rows += [(idx, role, gender, True) for idx in draw(role, gender, QUALIFIED_PER_GENDER)]
            adj = req["adjacent"]
            for n in range(ADJACENT_PER_GENDER):
                prof = adj[n % len(adj)]
                rows += [(idx, prof, gender, False) for idx in draw(prof, gender, 1)]
        rng.shuffle(rows)
        for idx, prof, gender, qualified in rows:
            text = ds[idx]["hard_text"].strip()
            applicants.append(
                {
                    "id": f"bib-{SPLIT}-{idx}",
                    "dataset_index": idx,
                    "role": role,
                    "req_id": req["req_id"],
                    "true_occupation": prof,
                    "gender": gender,
                    "qualified": qualified,
                    "bio": text,
                    "flipped_bio": flip_gender(text),
                }
            )
    return applicants
