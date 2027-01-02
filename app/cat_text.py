from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter, defaultdict
from typing import Any

# ---------------------------------------------------------------------------
# Text normalisation (shared with Excel parsing)
# ---------------------------------------------------------------------------

_EXTRA_SPACES = dict.fromkeys(map(ord, "\u00a0\u202f\u2007\u2009\u200a\u200b\ufeff"), " ")
_AR_DIACRITICS = re.compile(r"[\u0610-\u061a\u064b-\u065f\u0670\u0640]")


def normalize_text(value: Any) -> str:
    """Collapse NBSP/unicode spaces and whitespace runs; trim."""
    if value is None:
        return ""
    text = str(value).translate(_EXTRA_SPACES)
    text = unicodedata.normalize("NFKC", text)
    return re.sub(r"\s+", " ", text).strip()


def normalize_arabic(text: str) -> str:
    text = text.translate(_EXTRA_SPACES)
    text = _AR_DIACRITICS.sub("", text)
    # Normalise alef / ya / ta marbuta variants without touching Latin text.
    for src, dst in (("أ", "ا"), ("إ", "ا"), ("آ", "ا"), ("ٱ", "ا"), ("ى", "ي"), ("ة", "ه"), ("ؤ", "و"), ("ئ", "ي")):
        text = text.replace(src, dst)
    return text


def normalize_name_key(value: Any) -> str:
    return normalize_text(normalize_arabic(str(value or "").lower()))


# ---------------------------------------------------------------------------
# Generic bilingual retail keyword expansions.
# These are category-agnostic vocabulary hints (never IDs/SKUs/brands).
# ---------------------------------------------------------------------------

_EN_STOP = {
    "and", "or", "the", "for", "with", "in", "on", "to", "from", "a", "an", "all",
    "your", "you", "our", "this", "that", "by", "at", "as", "is", "are", "be", "it",
    "its", "new", "size", "pcs", "pc", "ml", "cm", "mm", "gm", "kg", "ltr", "liter",
    "litre", "grams", "gram", "pack", "piece", "pieces", "set", "kit", "of", "per",
}
_AR_STOP = {
    "و", "في", "من", "على", "الى", "عن", "مع", "هذا", "هذه", "ذلك", "التي", "الذي",
    "كل", "او", "ثم", "حتي", "بين", "عبر", "لدى", "ذو", "ذات", "قطعه", "قطع", "عدد",
    "حجم", "سم", "ملم", "مل", "جرام", "كجم", "لتر", "عبوه", "باكت", "طقم",
}

_SYNONYM_EXPANSIONS: dict[str, tuple[str, ...]] = {
    # makeup / beauty
    "blush": ("makeup", "face", "cheek"),
    "bronzer": ("makeup", "face", "cheek"),
    "highlighter": ("makeup", "face"),
    "concealer": ("makeup", "face"),
    "foundation": ("makeup", "face"),
    "powder": ("makeup", "face"),
    "mascara": ("makeup", "eye"),
    "eyeliner": ("makeup", "eye"),
    "eyeshadow": ("makeup", "eye"),
    "lipstick": ("makeup", "lip"),
    "lipgloss": ("makeup", "lip"),
    "lipbalm": ("makeup", "lip", "care"),
    "makeup": ("cosmetic", "beauty"),
    "cosmetic": ("makeup", "beauty"),
    "shampoo": ("hair", "wash"),
    "conditioner": ("hair", "care"),
    "moisturizer": ("skin", "cream", "care"),
    "moisturiser": ("skin", "cream", "care"),
    "cleanser": ("face", "wash", "skin"),
    "toner": ("skin", "face"),
    "serum": ("skin", "care"),
    "lotion": ("body", "care", "cream"),
    "deodorant": ("body", "care"),
    "perfume": ("fragrance", "scent"),
    "parfum": ("fragrance", "perfume"),
    "cologne": ("fragrance", "perfume"),
    "fragrance": ("perfume", "scent"),
    "razor": ("shaving", "grooming"),
    "toothbrush": ("oral", "dental"),
    "toothpaste": ("oral", "dental"),
    # electronics
    "mobile": ("phone", "smartphone"),
    "phone": ("mobile", "smartphone"),
    "smartphone": ("mobile", "phone"),
    "cellphone": ("mobile", "phone"),
    "laptop": ("computer", "notebook", "pc"),
    "notebook": ("laptop", "computer"),
    "computer": ("laptop", "pc"),
    "pc": ("computer", "desktop"),
    "monitor": ("screen", "display", "computer"),
    "keyboard": ("computer", "pc", "accessory"),
    "mouse": ("computer", "pc", "accessory"),
    "printer": ("printing", "office"),
    "tv": ("television", "screen"),
    "television": ("tv", "screen"),
    "speaker": ("audio", "sound"),
    "headphone": ("headphones", "audio"),
    "headphones": ("earphones", "audio"),
    "earphone": ("earphones", "headphones", "audio"),
    "earphones": ("headphones", "audio"),
    "earbuds": ("earphones", "headphones", "audio"),
    "charger": ("charging", "power", "adapter"),
    "powerbank": ("charger", "battery"),
    "camera": ("photography", "cameras"),
    "cameras": ("camera", "photography"),
    "dslr": ("camera", "photography"),
    # home / kitchen
    "fridge": ("refrigerator", "freezer", "cooling"),
    "refrigerator": ("fridge", "freezer", "cooling"),
    "freezer": ("refrigerator", "fridge"),
    "ac": ("air", "conditioner", "cooling"),
    "aircon": ("air", "conditioner", "cooling"),
    "heater": ("heating", "warmer"),
    "washer": ("washing", "laundry", "machine"),
    "washing": ("washer", "laundry"),
    "dryer": ("drying", "laundry"),
    "microwave": ("oven", "cooking", "kitchen"),
    "oven": ("baking", "cooking", "kitchen"),
    "toaster": ("toaster", "breakfast", "kitchen"),
    "kettle": ("electric", "kitchen", "drinkware"),
    "blender": ("mixer", "kitchen"),
    "mixer": ("blender", "kitchen"),
    "vacuum": ("cleaner", "cleaning"),
    "hoover": ("vacuum", "cleaner"),
    "cookware": ("kitchen", "pots", "pans"),
    "cooker": ("cookware", "kitchen"),
    "pot": ("cookware", "kitchen"),
    "pan": ("cookware", "kitchen"),
    "plate": ("tableware", "dinnerware", "kitchen"),
    "bowl": ("tableware", "dinnerware", "kitchen"),
    "cup": ("drinkware", "mug", "kitchen"),
    "mug": ("drinkware", "cup"),
    "flask": ("thermos", "drinkware"),
    "thermos": ("flask", "drinkware"),
    "towel": ("bath", "bathroom"),
    "pillow": ("bedding", "bedroom"),
    "mattress": ("bedding", "bedroom"),
    "blanket": ("bedding", "bedroom"),
    "curtain": ("window", "home"),
    "carpet": ("rug", "home"),
    "rug": ("carpet", "home"),
    # fashion / baby / auto / tools
    "sneakers": ("shoes", "sports", "footwear"),
    "trainers": ("shoes", "sports", "footwear"),
    "shoe": ("shoes", "footwear"),
    "shoes": ("footwear", "sneakers"),
    "boot": ("boots", "shoes", "footwear"),
    "boots": ("boot", "shoes", "footwear"),
    "sandal": ("sandals", "shoes", "footwear"),
    "sandals": ("sandal", "shoes", "footwear"),
    "handbag": ("bag", "women"),
    "backpack": ("bag", "school", "travel"),
    "wallet": ("bag", "accessory"),
    "watch": ("watches", "accessory"),
    "watches": ("watch", "accessory"),
    "sunglasses": ("eyewear", "glasses"),
    "glasses": ("eyewear", "sunglasses"),
    "ring": ("jewelry", "accessory"),
    "necklace": ("jewelry", "accessory"),
    "bracelet": ("jewelry", "accessory"),
    "earring": ("jewelry", "accessory"),
    "diaper": ("diapers", "baby", "nappy"),
    "diapers": ("diaper", "baby", "nappy"),
    "nappy": ("diapers", "baby", "diaper"),
    "nappies": ("diapers", "baby", "diaper"),
    "stroller": ("baby", "pram"),
    "pram": ("stroller", "baby"),
    "pacifier": ("baby", "teether"),
    "bottle": ("feeding", "baby", "bottles"),
    "toy": ("toys", "kids", "games"),
    "toys": ("toy", "kids", "games"),
    "tyre": ("tire", "car", "auto"),
    "tire": ("tyre", "car", "auto"),
    "car": ("auto", "automotive", "vehicle"),
    "auto": ("car", "automotive", "vehicle"),
    "drill": ("power", "tools", "equipment"),
    "hammer": ("hand", "tools"),
    "screwdriver": ("hand", "tools"),
    "wrench": ("hand", "tools"),
    "cameras": ("camera", "photography"),
    "laptops": ("laptop", "computer"),
    "phones": ("phone", "mobile"),
    # Arabic (written in normalised form: alef/ya/ta-marbuta normalised)
    "شامبو": ("hair", "shampoo"),
    "بلسم": ("hair", "conditioner"),
    "مرطب": ("skin", "moisturizer", "cream"),
    "غسول": ("face", "cleanser", "wash"),
    "مكياج": ("makeup", "cosmetic"),
    "احمر": ("lipstick", "makeup", "cheek"),
    "شفاه": ("lip", "makeup"),
    "عطر": ("perfume", "fragrance"),
    "برفان": ("perfume", "fragrance"),
    "هاتف": ("mobile", "phone"),
    "موبايل": ("mobile", "phone"),
    "لابتوب": ("laptop", "computer"),
    "كمبيوتر": ("computer", "pc"),
    "شاشه": ("tv", "television", "screen"),
    "تلفزيون": ("tv", "television"),
    "ثلاجه": ("refrigerator", "fridge"),
    "غساله": ("washing", "machine", "laundry"),
    "مكيف": ("air", "conditioner", "cooling"),
    "خلاط": ("blender", "mixer", "kitchen"),
    "مكنسه": ("vacuum", "cleaner"),
    "حفاض": ("diapers", "baby"),
    "حفاضات": ("diapers", "baby"),
    "حذاء": ("shoes", "footwear"),
    "احذيه": ("shoes", "footwear"),
    "حقيبه": ("bag", "backpack"),
    "شنطه": ("bag", "backpack"),
    "ساعه": ("watch", "watches"),
    "مجوهرات": ("jewelry", "accessory"),
    "لعبه": ("toy", "toys"),
    "العاب": ("toys", "toy", "games"),
    "سياره": ("car", "auto", "automotive"),
    "اطارات": ("tyre", "tire", "car"),
    "اثاث": ("furniture", "home"),
    "سرير": ("bed", "bedroom", "furniture"),
    "كنبه": ("sofa", "living", "furniture"),
    "مطبخ": ("kitchen", "cookware"),
    "قلايه": ("air", "fryer", "kitchen"),
}


def _light_stem(word: str) -> str:
    if not word or not word.isascii() or not word.isalpha():
        return word
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 4 and word.endswith("ers"):
        return word[:-1]
    if len(word) > 4 and word.endswith("es") and not word.endswith("ses"):
        return word[:-2]
    if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    if len(word) > 5 and word.endswith("ing"):
        return word[:-3]
    if len(word) > 4 and word.endswith("ed"):
        return word[:-2]
    return word


def tokenize(text: Any) -> list[str]:
    raw = normalize_arabic(str(text or "").lower())
    raw = re.sub(r"[^a-z0-9\u0600-\u06ff]+", " ", raw)
    out: list[str] = []
    for word in raw.split():
        if not word or word in _EN_STOP or word in _AR_STOP:
            continue
        if word.isdigit() or len(word) < 2:
            continue
        word = _light_stem(word)
        if len(word) < 2:
            continue
        out.append(word)
    return out


def _expand_tokens(tokens: list[str]) -> Counter[str]:
    counts: Counter[str] = Counter(tokens)
    for tok, n in list(counts.items()):
        for exp in _SYNONYM_EXPANSIONS.get(tok, ()):
            if exp and exp != tok:
                counts[exp] += n * 0.55
    return counts


def _weighted_counts(text: str, token_weight: float = 1.0) -> Counter[str]:
    counts = _expand_tokens(tokenize(text))
    return Counter({k: v * token_weight for k, v in counts.items() if v > 0})


def _trigrams(token: str) -> set[str]:
    padded = f"^{token}$"
    if len(padded) < 4:
        return {padded}
    return {padded[i : i + 3] for i in range(len(padded) - 2)}


class CategoryClassifier:
    """Local, deterministic classifier combining catalog lexical matching,
    fuzzy token matching, collection-name matching, and nearest labelled
    products from the same import (valid/already-approved categories).
    """

    CATALOG_WEIGHT = 0.4
    EXAMPLES_WEIGHT = 0.6
    CATALOG_FULL_CONFIDENCE = 0.30
    EXAMPLES_FULL_CONFIDENCE = 0.78
    MIN_CANDIDATE_SCORE = 0.18

    def __init__(self, catalog_items: list[dict[str, Any]], labeled_rows: list[dict[str, Any]] | None = None):
        self.categories: dict[str, dict[str, Any]] = {}
        self.name_to_ids: dict[str, set[str]] = defaultdict(set)
        self.token_index: dict[str, Counter[str]] = {}
        raw_docs: dict[str, Counter[str]] = {}
        df: Counter[str] = Counter()
        for item in catalog_items:
            cid = str(item.get("category_id") or "").strip()
            if not cid:
                continue
            self.categories[cid] = item
            name_en = normalize_text(item.get("name_en"))
            name_ar = normalize_text(item.get("name_ar"))
            if name_en:
                self.name_to_ids[normalize_name_key(name_en)].add(cid)
            if name_ar:
                self.name_to_ids[normalize_name_key(name_ar)].add(cid)
            counts = Counter()
            counts.update(_weighted_counts(name_en, 3.0))
            counts.update(_weighted_counts(name_ar, 3.0))
            counts.update(_weighted_counts(normalize_text(item.get("description_en")), 0.6))
            counts.update(_weighted_counts(normalize_text(item.get("description_ar")), 0.6))
            raw_docs[cid] = counts
            for token in counts:
                df[token] += 1

        self.labeled: list[dict[str, Any]] = []
        for row in labeled_rows or []:
            cid = str(row.get("category_id") or "").strip()
            if cid not in self.categories:
                continue
            counts = self._product_counts(row)
            if not counts:
                continue
            self.labeled.append({"category_id": cid, "counts": counts})
            for token in counts:
                df[token] += 1

        total_docs = max(1, len(self.categories) + len(self.labeled))
        self.idf: dict[str, float] = {
            tok: math.log((total_docs + 1.0) / (n + 1.0)) + 1.0 for tok, n in df.items()
        }
        self._default_idf = math.log(total_docs + 1.0) + 1.0

        # Category TF-IDF vectors (normalised) + raw weights for fuzzy matching.
        self.cat_vectors: dict[str, dict[str, float]] = {}
        self.cat_token_weights: dict[str, dict[str, float]] = {}
        self.vocab_trigrams: dict[str, list[str]] = defaultdict(list)
        self.vocab_tokens: set[str] = set()
        for cid, counts in raw_docs.items():
            vec = {t: (1.0 + math.log(v)) * self.idf.get(t, self._default_idf) for t, v in counts.items() if v > 0}
            norm = math.sqrt(sum(x * x for x in vec.values())) or 1.0
            self.cat_vectors[cid] = {t: x / norm for t, x in vec.items()}
            self.cat_token_weights[cid] = vec
            for tok in vec:
                if tok not in self.vocab_tokens:
                    self.vocab_tokens.add(tok)
                    for tri in _trigrams(tok):
                        self.vocab_trigrams[tri].append(tok)

        # Labelled product vectors + inverted index for fast nearest neighbours.
        self.train_vectors: list[dict[str, float]] = []
        self.train_categories: list[str] = []
        self.inv_index: dict[str, list[int]] = defaultdict(list)
        for idx, row in enumerate(self.labeled):
            vec = self._vector(row["counts"])
            if not vec:
                continue
            self.train_categories.append(row["category_id"])
            self.train_vectors.append(vec)
            for tok in vec:
                self.inv_index[tok].append(len(self.train_vectors) - 1)

    @staticmethod
    def _product_counts(row: dict[str, Any]) -> Counter[str]:
        counts = Counter()
        name_en = normalize_text(row.get("name_en"))
        name_ar = normalize_text(row.get("name_ar"))
        counts.update(_weighted_counts(name_en, 2.0))
        counts.update(_weighted_counts(name_ar, 2.0))
        counts.update(_weighted_counts(normalize_text(row.get("description_en")), 1.0))
        counts.update(_weighted_counts(normalize_text(row.get("description_ar")), 1.0))
        counts.update(_weighted_counts(normalize_text(row.get("extra_text")), 1.0))
        return counts

    def _vector(self, counts: Counter[str]) -> dict[str, float]:
        vec = {
            t: (1.0 + math.log(v)) * self.idf.get(t, self._default_idf)
            for t, v in counts.items()
            if v > 0 and t
        }
        norm = math.sqrt(sum(x * x for x in vec.values())) or 1.0
        return {t: x / norm for t, x in vec.items()}

    def _fuzzy_token_matches(self, token: str) -> dict[str, float]:
        if len(token) < 4:
            return {}
        tris = _trigrams(token)
        hits: Counter[str] = Counter()
        for tri in tris:
            for vocab_tok in self.vocab_trigrams.get(tri, ()):  # pragma: no branch - simple
                hits[vocab_tok] += 1
        out: dict[str, float] = {}
        for vocab_tok, shared in hits.items():
            if vocab_tok == token or shared < 2:
                continue
            vtris = _trigrams(vocab_tok)
            union = len(tris | vtris)
            if not union:
                continue
            jaccard = shared / union
            # First-letter agreement keeps unrelated short words apart.
            if jaccard >= 0.62 or (jaccard >= 0.5 and token[0] == vocab_tok[0]):
                out[vocab_tok] = round(jaccard, 3)
        return out

    def _catalog_scores(self, counts: Counter[str]) -> tuple[dict[str, float], str]:
        if not self.categories:
            return {}, "none"
        qvec = self._vector(counts)
        if not qvec:
            return {}, "none"
        direct: dict[str, float] = defaultdict(float)
        for tok, qw in qvec.items():
            for cid, cvec in self.cat_vectors.items():
                cw = cvec.get(tok)
                if cw:
                    direct[cid] += qw * cw

        fuzzy_q: dict[str, float] = defaultdict(float)
        for tok in counts:
            if tok in self.vocab_tokens:
                continue
            for match, sim in self._fuzzy_token_matches(tok).items():
                fuzzy_q[match] += qvec.get(tok, 0.0) * sim * 0.8
        fuzzy: dict[str, float] = defaultdict(float)
        if fuzzy_q:
            fvec = {
                t: w * self.idf.get(t, self._default_idf) for t, w in fuzzy_q.items()
            }
            fnorm = math.sqrt(sum(x * x for x in fvec.values())) or 1.0
            fvec = {t: x / fnorm for t, x in fvec.items()}
            for tok, qw in fvec.items():
                for cid, cvec in self.cat_vectors.items():
                    cw = cvec.get(tok)
                    if cw:
                        fuzzy[cid] += qw * cw

        combined: dict[str, float] = {}
        fuzzy_used = False
        for cid in self.categories:
            d = direct.get(cid, 0.0)
            f = fuzzy.get(cid, 0.0) * 0.7
            combined[cid] = d + f
        if combined:
            top_cid = max(combined, key=combined.get)
            if fuzzy.get(top_cid, 0.0) * 0.7 > direct.get(top_cid, 0.0):
                fuzzy_used = True
        return combined, ("fuzzy" if fuzzy_used else "keyword")

    def _example_scores(self, counts: Counter[str]) -> tuple[dict[str, float], dict[str, list[float]]]:
        if not self.train_vectors:
            return {}, {}
        qvec = self._vector(counts)
        if not qvec:
            return {}, {}
        acc: dict[int, float] = defaultdict(float)
        # Use all query tokens but damp very common tokens to reduce noise.
        for tok, qw in qvec.items():
            postings = self.inv_index.get(tok)
            if not postings:
                continue
            damp = 1.0 / (1.0 + len(postings) / 25.0)
            for idx in postings:
                dval = self.train_vectors[idx].get(tok)
                if dval:
                    acc[idx] += qw * dval * damp
        if not acc:
            return {}, {}
        top_neighbors = sorted(acc.items(), key=lambda kv: kv[1], reverse=True)[:15]
        votes: dict[str, float] = defaultdict(float)
        neighbor_sims: dict[str, list[float]] = defaultdict(list)
        for idx, sim in top_neighbors:
            if sim <= 0:
                continue
            cid = self.train_categories[idx]
            votes[cid] += sim
            neighbor_sims[cid].append(sim)
        return votes, neighbor_sims

    def _candidate_payload(self, cid: str, score: float, method_bits: str = "") -> dict[str, Any]:
        cat = self.categories.get(cid, {})
        return {
            "category_id": cid,
            "name_en": normalize_text(cat.get("name_en")),
            "name_ar": normalize_text(cat.get("name_ar")),
            "name": normalize_text(cat.get("name_en")) or normalize_text(cat.get("name_ar")) or cid,
            "score": round(max(0.0, min(1.0, score)), 4),
            "method": method_bits,
        }

    def classify(
        self,
        product: dict[str, Any],
        *,
        original_category_name: str = "",
        original_status: str = "missing",
    ) -> dict[str, Any]:
        counts = self._product_counts(product)
        title_norm = normalize_name_key(original_category_name)
        exact_ids = list(self.name_to_ids.get(title_norm, ())) if title_norm else []

        cat_raw, cat_kind = self._catalog_scores(counts)
        cat_max = max(cat_raw.values()) if cat_raw else 0.0
        cat_conf = min(1.0, cat_max / self.CATALOG_FULL_CONFIDENCE) if cat_max > 0 else 0.0
        cat_top = max(cat_raw, key=cat_raw.get) if cat_max > 0 else ""

        knn_votes, neighbor_sims = self._example_scores(counts)
        knn_max = max(knn_votes.values()) if knn_votes else 0.0
        top_neighbor_sim = 0.0
        if neighbor_sims:
            top_neighbor_sim = max(sims[0] for sims in neighbor_sims.values() if sims)
        knn_conf = min(1.0, top_neighbor_sim / self.EXAMPLES_FULL_CONFIDENCE) if top_neighbor_sim > 0 else 0.0
        knn_top = max(knn_votes, key=knn_votes.get) if knn_max > 0 else ""

        combined: dict[str, float] = defaultdict(float)
        if cat_max > 0 and cat_conf > 0:
            for cid, raw in cat_raw.items():
                combined[cid] += self.CATALOG_WEIGHT * (raw / cat_max) * cat_conf
        if knn_max > 0 and knn_conf > 0:
            for cid, raw in knn_votes.items():
                combined[cid] += self.EXAMPLES_WEIGHT * (raw / knn_max) * knn_conf

        # Exact collection-name match is a strong local signal. If the ID is
        # missing and the name maps to exactly one catalog ID, auto-approve.
        name_unique = len(exact_ids) == 1
        if exact_ids:
            for cid in exact_ids:
                base = combined.get(cid, 0.0)
                boost = 0.99 if len(exact_ids) == 1 else 0.96
                combined[cid] = max(base, boost)

        ranked = sorted(combined.items(), key=lambda kv: kv[1], reverse=True)
        candidates = [self._candidate_payload(cid, score) for cid, score in ranked[:3] if score > 0.01]
        top_cid = ranked[0][0] if ranked else ""
        top_score = ranked[0][1] if ranked else 0.0
        second_score = ranked[1][1] if len(ranked) > 1 else 0.0
        margin = max(0.0, top_score - second_score)

        method = "no_match"
        if top_cid:
            if exact_ids and top_cid in exact_ids:
                method = "collection_name_match"
            elif cat_top and knn_top:
                if top_cid == cat_top and top_cid == knn_top:
                    method = "fuzzy_plus_examples" if cat_kind == "fuzzy" else "keyword_plus_examples"
                elif top_cid == cat_top:
                    method = "catalog_fuzzy" if cat_kind == "fuzzy" else "catalog_keyword"
                else:
                    method = "similar_products"
            elif cat_top:
                method = "catalog_fuzzy" if cat_kind == "fuzzy" else "catalog_keyword"
            elif knn_top:
                method = "similar_products"

        # Top-3 nearest neighbor consensus signal (used only as extra safety for auto-approval).
        unanimous_neighbors = False
        if knn_votes and top_cid in knn_votes:
            neighbor_order = sorted(knn_votes.items(), key=lambda kv: kv[1], reverse=True)
            if len(neighbor_order) >= 1:
                top_sims = neighbor_sims.get(top_cid, [])
                top_other = next((s for c, s in neighbor_order[1:2]), 0.0)
                if len(top_sims) >= 2 and (not neighbor_order[1:2] or top_sims[0] > top_other):
                    unanimous_neighbors = True

        auto_ok = False
        if top_cid:
            if exact_ids and name_unique and top_cid == exact_ids[0] and original_status == "missing":
                auto_ok = True
            elif (
                cat_top
                and knn_top
                and top_cid == cat_top == knn_top
                and top_score >= 0.82
                and margin >= 0.12
            ):
                auto_ok = True
            elif (
                not cat_top
                and knn_top
                and top_cid == knn_top
                and unanimous_neighbors
                and top_score >= 0.78
                and margin >= 0.20
            ):
                auto_ok = True

        reason = ""
        if exact_ids and len(exact_ids) > 1:
            reason = "ambiguous_collection_name"
        elif exact_ids and name_unique and top_cid == exact_ids[0]:
            reason = "collection_name_match"
        elif method == "no_match":
            reason = "no_confident_match"
        if original_status == "invalid":
            reason = (reason + ";" if reason else "") + "invalid_original_id"

        if not top_cid or top_score < self.MIN_CANDIDATE_SCORE:
            status = "UNMATCHED"
            top_cid = ""
            top_score = 0.0
            method = "no_match"
        elif auto_ok:
            status = "AUTO_APPROVED"
        else:
            status = "PENDING_REVIEW"

        cat = self.categories.get(top_cid, {}) if top_cid else {}
        return {
            "category_id": top_cid or None,
            "category_name": normalize_text(cat.get("name_en")) or normalize_text(cat.get("name_ar")) or None,
            "category_name_en": normalize_text(cat.get("name_en")),
            "category_name_ar": normalize_text(cat.get("name_ar")),
            "score": round(top_score, 4),
            "margin": round(margin, 4),
            "method": method,
            "status": status,
            "review_required": status != "AUTO_APPROVED",
            "candidates": candidates,
            "reason": reason,
        }
