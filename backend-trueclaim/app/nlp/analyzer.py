"""Module 4: Multilingual NLP for e-commerce return-reason analysis."""

from pathlib import Path
import re
from typing import Any

from app.core.config import Settings
from app.core.constants import NLPStatus, RETURN_CLASSES
from app.core.logging import get_logger
from app.features.preprocessing import PreprocessedReturnRecord
from app.schemas.common import ClassProbabilities
from app.schemas.prediction import NLPFindings


logger = get_logger(__name__)

# Lightweight Unicode script & multilingual cue patterns used for metadata & mock dev testing
_CYRILLIC_RE = re.compile(r"[\u0400-\u04FF]")
_ARABIC_RE = re.compile(r"[\u0600-\u06FF]")
_CJK_RE = re.compile(r"[\u4E00-\u9FFF\u3040-\u30FF\uAC00-\uD7AF]")
_DEVANAGARI_RE = re.compile(r"[\u0900-\u097F]")

# Multilingual keyword signals used ONLY in explicit mock_development mode
_MOCK_THEME_KEYWORDS: dict[str, tuple[str, ...]] = {
    "genuine_quality": (
        "broken", "defect", "defective", "damaged", "torn", "stitch", "stain",
        "stopped working", "faulty", "crack", "defekt", "kaputt", "roto", "dañado",
        "cassé", "défectueux", "t割れ", "破損", "壊れ",
    ),
    "genuine_fit": (
        "size", "fit", "too small", "too large", "tight", "loose", "runs small",
        "runs large", "talla", "pequeño", "grande", "taille", "trop petit", "größe",
        "zu klein", "サイズ",
    ),
    "genuine_wrong_item": (
        "wrong item", "wrong color", "wrong colour", "different item", "not what i ordered",
        "missing part", "incorrect item", "articulo equivocado", "mauvais article",
        "falscher artikel", "違う商品",
    ),
    "abusive": (
        "empty box", "never arrived", "already worn", "full refund keep", "chargeback",
        "dispute", "threat", "scam", "lost package",
    ),
}


def detect_script_and_language(text: str, language_hint: str | None = None) -> tuple[str, str]:
    """Detect script family and language code safely without external network calls."""
    if not text:
        return "none", language_hint or "unknown"

    if _CJK_RE.search(text):
        script = "cjk"
    elif _ARABIC_RE.search(text):
        script = "arabic"
    elif _CYRILLIC_RE.search(text):
        script = "cyrillic"
    elif _DEVANAGARI_RE.search(text):
        script = "devanagari"
    else:
        script = "latin"

    if language_hint:
        return script, language_hint.lower()

    try:
        from langdetect import detect  # optional lightweight detector if installed

        detected = detect(text)
        return script, str(detected).lower()
    except Exception:
        return script, "unknown"


class MultilingualReturnNLPAnalyzer:
    """Multilingual NLP analyzer backed by Hugging Face Transformers when local weights exist."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._pipeline: Any = None
        self._status: NLPStatus = NLPStatus.MODEL_NOT_LOADED
        self._load_error: str | None = None
        self._initialize_model()

    def _initialize_model(self) -> None:
        model_source: str | None = None
        if self._settings.nlp_local_model_path is not None:
            local_path = Path(self._settings.nlp_local_model_path)
            if local_path.exists():
                model_source = str(local_path)
        elif not self._settings.nlp_local_files_only:
            model_source = self._settings.nlp_model_name

        if model_source is None:
            self._status = (
                NLPStatus.MOCK_DEVELOPMENT
                if self._settings.is_mock_mode
                else NLPStatus.MODEL_NOT_LOADED
            )
            logger.info(
                "NLP transformer weights not loaded locally; status=%s",
                self._status.value,
            )
            return

        try:
            from transformers import AutoModelForSequenceClassification, AutoTokenizer, pipeline

            tokenizer = AutoTokenizer.from_pretrained(
                model_source,
                local_files_only=self._settings.nlp_local_files_only,
            )
            model = AutoModelForSequenceClassification.from_pretrained(
                model_source,
                local_files_only=self._settings.nlp_local_files_only,
            )
            self._pipeline = pipeline(
                "text-classification",
                model=model,
                tokenizer=tokenizer,
                top_k=None,
                truncation=True,
                max_length=self._settings.nlp_max_length,
            )
            self._status = NLPStatus.LOADED
            logger.info("Loaded Hugging Face NLP model from %s", model_source)
        except Exception as exc:
            self._load_error = str(exc)
            self._pipeline = None
            self._status = (
                NLPStatus.MOCK_DEVELOPMENT
                if self._settings.is_mock_mode
                else NLPStatus.MODEL_NOT_LOADED
            )
            logger.warning(
                "Could not load Hugging Face NLP model (%s); status=%s",
                exc,
                self._status.value,
            )

    @property
    def status(self) -> NLPStatus:
        return self._status

    def analyze(self, record: PreprocessedReturnRecord) -> NLPFindings:
        """Analyze multilingual return-reason text and produce structured NLP findings."""
        text = record.reason_text_clean
        text_length = len(text)
        word_count = len(text.split()) if text else 0
        has_meaningful_text = word_count >= 2
        script_type, detected_language = detect_script_and_language(text, record.language_hint)

        # Case 1: Real Hugging Face transformer pipeline loaded
        if self._pipeline is not None and text:
            raw_scores = self._pipeline(text)
            label_scores = self._map_hf_scores_to_classes(raw_scores)
            top_theme = max(label_scores.as_dict().items(), key=lambda item: item[1])[0]
            consistency = self._assess_reason_consistency(record.reason_code, top_theme)
            return NLPFindings(
                nlp_status=NLPStatus.LOADED,
                is_mock=False,
                model_name=self._settings.nlp_model_name,
                detected_language=detected_language,
                script_type=script_type,
                text_length=text_length,
                word_count=word_count,
                has_meaningful_text=has_meaningful_text,
                inferred_reason_theme=top_theme,
                reason_code_consistency=consistency,
                sentiment_signal="neutral",
                nlp_risk_score=round(label_scores.abusive, 6),
                class_signal_scores=label_scores,
                key_phrases=[],
                notes="Computed via Hugging Face Transformers sequence classification.",
            )

        # Case 2: Mock / development mode (explicitly labelled, deterministic heuristic)
        if self._settings.is_mock_mode:
            return self._mock_analyze(
                record=record,
                text=text,
                text_length=text_length,
                word_count=word_count,
                has_meaningful_text=has_meaningful_text,
                script_type=script_type,
                detected_language=detected_language,
            )

        # Case 3: Production / strict mode without loaded NLP weights -> no fabricated scores
        return NLPFindings(
            nlp_status=NLPStatus.MODEL_NOT_LOADED,
            is_mock=False,
            model_name=self._settings.nlp_model_name,
            detected_language=detected_language,
            script_type=script_type,
            text_length=text_length,
            word_count=word_count,
            has_meaningful_text=has_meaningful_text,
            inferred_reason_theme=None,
            reason_code_consistency="not_evaluated_model_not_loaded",
            sentiment_signal=None,
            nlp_risk_score=None,
            class_signal_scores=None,
            key_phrases=[],
            notes=(
                "Fine-tuned multilingual transformer weights are not loaded. "
                "Returning deterministic text metadata only without fabricated NLP scores."
            ),
        )

    def _map_hf_scores_to_classes(self, raw_scores: Any) -> ClassProbabilities:
        items = raw_scores[0] if raw_scores and isinstance(raw_scores[0], list) else raw_scores
        score_map = {cls: 0.0 for cls in RETURN_CLASSES}
        for entry in items:
            label = str(entry.get("label", "")).lower()
            if label in score_map:
                score_map[label] = float(entry.get("score", 0.0))
        total = sum(score_map.values())
        if total <= 0.0:
            uniform = 1.0 / len(RETURN_CLASSES)
            score_map = {cls: uniform for cls in RETURN_CLASSES}
        else:
            score_map = {cls: val / total for cls, val in score_map.items()}
        return ClassProbabilities(**score_map)

    def _assess_reason_consistency(self, reason_code: str, theme: str) -> str:
        if theme == "abusive":
            return "potential_mismatch"
        if "size" in reason_code or "fit" in reason_code:
            return "consistent" if theme == "genuine_fit" else "mixed"
        if "wrong" in reason_code:
            return "consistent" if theme == "genuine_wrong_item" else "mixed"
        if "defect" in reason_code or "damag" in reason_code or "quality" in reason_code:
            return "consistent" if theme == "genuine_quality" else "mixed"
        return "neutral"

    def _mock_analyze(
        self,
        record: PreprocessedReturnRecord,
        text: str,
        text_length: int,
        word_count: int,
        has_meaningful_text: bool,
        script_type: str,
        detected_language: str,
    ) -> NLPFindings:
        lowered = text.lower()
        scores = {
            "abusive": 0.12,
            "genuine_quality": 0.28,
            "genuine_fit": 0.30,
            "genuine_wrong_item": 0.30,
        }
        matched_phrases: list[str] = []

        for cls_name, keywords in _MOCK_THEME_KEYWORDS.items():
            hits = [kw for kw in keywords if kw in lowered]
            if hits:
                matched_phrases.extend(hits[:3])
                scores[cls_name] += 0.35 * min(len(hits), 2)

        # Lightly align with structured reason_code if text is short/empty
        rc = record.reason_code
        if "size" in rc or "fit" in rc:
            scores["genuine_fit"] += 0.20
        elif "wrong" in rc:
            scores["genuine_wrong_item"] += 0.20
        elif "defect" in rc or "damag" in rc or "quality" in rc:
            scores["genuine_quality"] += 0.20

        if not has_meaningful_text:
            scores["abusive"] += 0.10

        total = sum(scores.values())
        normalized = {k: round(v / total, 6) for k, v in scores.items()}
        # Adjust rounding residual on largest key
        residual = 1.0 - sum(normalized.values())
        top_key = max(normalized.items(), key=lambda x: x[1])[0]
        normalized[top_key] = round(normalized[top_key] + residual, 6)

        probs = ClassProbabilities(**normalized)
        top_theme, _ = probs.top_class()
        consistency = self._assess_reason_consistency(rc, top_theme)

        return NLPFindings(
            nlp_status=NLPStatus.MOCK_DEVELOPMENT,
            is_mock=True,
            model_name=f"{self._settings.nlp_model_name} (mock-dev-heuristic)",
            detected_language=detected_language,
            script_type=script_type,
            text_length=text_length,
            word_count=word_count,
            has_meaningful_text=has_meaningful_text,
            inferred_reason_theme=top_theme,
            reason_code_consistency=consistency,
            sentiment_signal="negative" if top_theme in ("genuine_quality", "abusive") else "neutral",
            nlp_risk_score=round(probs.abusive, 6),
            class_signal_scores=probs,
            key_phrases=matched_phrases[:5],
            notes=(
                "MOCK DEVELOPMENT MODE: Heuristic multilingual lexicon signal used for API "
                "integration testing only. Do not interpret as trained transformer accuracy."
            ),
        )
