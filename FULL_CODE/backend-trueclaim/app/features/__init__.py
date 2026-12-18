"""Feature engineering, validation, preprocessing, and behavioural analysis."""

from app.features.behavioural import BehaviouralAnalysisResult, CustomerBehaviouralAnalyzer
from app.features.engineering import (
    CATEGORICAL_FEATURES,
    FEATURE_COLUMNS,
    NUMERIC_FEATURES,
    EngineeredFeatures,
    StructuredFeatureEngineer,
)
from app.features.preprocessing import PreprocessedReturnRecord, ReturnPreprocessor

__all__ = [
    "BehaviouralAnalysisResult",
    "CATEGORICAL_FEATURES",
    "CustomerBehaviouralAnalyzer",
    "EngineeredFeatures",
    "FEATURE_COLUMNS",
    "NUMERIC_FEATURES",
    "PreprocessedReturnRecord",
    "ReturnPreprocessor",
    "StructuredFeatureEngineer",
]
