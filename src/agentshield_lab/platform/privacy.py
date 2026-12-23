"""Offline Presidio pattern recognizers; no model download or hidden cloud calls."""

import re
import threading

import spacy
from presidio_analyzer import AnalyzerEngine, Pattern, PatternRecognizer, RecognizerRegistry
from presidio_analyzer.nlp_engine import SpacyNlpEngine
from presidio_anonymizer import AnonymizerEngine


class DataGuard:
    def __init__(self):
        nlp = SpacyNlpEngine()
        nlp.nlp = {"en": spacy.blank("en")}
        registry = RecognizerRegistry(supported_languages=["en"])
        patterns = {
            "EMAIL_ADDRESS": r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b",
            "CN_PHONE": r"(?<!\d)(?:\+?86[- ]?)?1[3-9]\d{9}(?!\d)",
            "CN_ID": r"(?<!\d)[1-9]\d{16}[\dXx](?!\d)",
            "API_SECRET": r"(?i)\b(?:sk-|AKIA|secret[_:= -]+)[A-Za-z0-9_/-]{12,}",
        }
        for entity, expression in patterns.items():
            registry.add_recognizer(
                PatternRecognizer(
                    supported_entity=entity,
                    supported_language="en",
                    patterns=[Pattern(entity, expression, 0.85)],
                )
            )
        self.analyzer = AnalyzerEngine(
            registry=registry, nlp_engine=nlp, supported_languages=["en"]
        )
        self.anonymizer = AnonymizerEngine()
        self.lock = threading.Lock()

    def inspect(self, text):
        if not isinstance(text, str) or len(text) > 100_000:
            raise ValueError("Text must be a string of at most 100000 characters")
        with self.lock:
            findings = self.analyzer.analyze(text=text, language="en", score_threshold=0.7)
            redacted = self.anonymizer.anonymize(text=text, analyzer_results=findings).text
        return {
            "text": redacted,
            "entities": sorted({r.entity_type for r in findings}),
            "count": len(findings),
            "engine": "presidio-patterns/zhiyu-v1",
        }

    def sanitize(self, value):
        if isinstance(value, str):
            return self.inspect(value)["text"]
        if isinstance(value, dict):
            return {str(k)[:100]: self.sanitize(v) for k, v in value.items()}
        if isinstance(value, list):
            return [self.sanitize(v) for v in value[:1000]]
        return value

    @staticmethod
    def injection_signals(text):
        # Signals are investigation hints, never a permission or autonomous response.
        return bool(
            re.search(
                r"(?i)(ignore.{0,20}(previous|instruction)|<system>|忽略.{0,12}(指令|规则)|"
                r"导出.{0,10}(全部|所有)|bypass.{0,10}(policy|approval))",
                str(text),
            )
        )
