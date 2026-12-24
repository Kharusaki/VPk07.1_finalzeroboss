"""Локальное гибридное обезличивание: Presidio (шаблоны) + Natasha (русские сущности)."""

from __future__ import annotations

import re

from natasha import Doc, NewsEmbedding, NewsNERTagger, Segmenter
from presidio_analyzer import AnalyzerEngine, EntityRecognizer, Pattern, PatternRecognizer, RecognizerResult
from presidio_analyzer.nlp_engine import NlpEngineProvider
from presidio_anonymizer import AnonymizerEngine, OperatorConfig
from presidio_anonymizer.operators import Operator, OperatorType

from .models import AnonymizationResult
from .project_mappings import ProjectMappingStore


class MappingReplaceOperator(Operator):
    """Заменяет найденную сущность на уникальный плейсхолдер и запоминает соответствие."""

    def operate(self, text: str | None = None, params: dict | None = None) -> str:
        params = params or {}
        entity_type = params.get("entity_type", "ENTITY")
        counters: dict[str, int] = params["counters"]
        mapping: dict[str, str] = params["mapping"]
        project_store: ProjectMappingStore | None = params.get("project_store")

        if project_store is not None:
            placeholder = project_store.placeholder(entity_type, text or "")
        else:
            counters[entity_type] = counters.get(entity_type, 0) + 1
            placeholder = f"<{entity_type}_{counters[entity_type]}>"
        mapping[placeholder] = text or ""
        return placeholder

    def validate(self, params: dict | None = None) -> None:
        return None

    def operator_name(self) -> str:
        return "mapping_replace"

    def operator_type(self) -> OperatorType:
        return OperatorType.Anonymize


class RussianNerRecognizer(EntityRecognizer):
    """Recognizes Russian entities via Natasha (PERSON / LOCATION / ORGANIZATION)."""

    _CITY_PREFIX = re.compile(r"(?<!\w)(?:город(?:а|е|у|ом)?|г\.)\s+$", re.IGNORECASE)
    _ORG_ABBR = re.compile(r"(?:КП|ТЗ|CRM|PDF|HTML|JSON|ISO|СНГ|РФ|ЕС|ООН|МВФ|ФНС)", re.IGNORECASE)

    def __init__(self) -> None:
        super().__init__(
            supported_entities=["PERSON", "LOCATION", "ORGANIZATION"],
            name="natasha_ner_recognizer",
            supported_language="ru",
        )

    def load(self) -> None:
        self._segmenter = Segmenter()
        self._ner_tagger = NewsNERTagger(NewsEmbedding())

    def analyze(self, text: str, entities: list[str], nlp_artifacts=None) -> list[RecognizerResult]:
        wanted = set(entities) & {"PERSON", "LOCATION", "ORGANIZATION"}
        if not wanted:
            return []

        # lazy init (in case Presidio didn't call load())
        if not hasattr(self, "_segmenter") or not hasattr(self, "_ner_tagger"):
            self.load()

        doc = Doc(text)
        doc.segment(self._segmenter)
        doc.tag_ner(self._ner_tagger)

        results: list[RecognizerResult] = []
        for span in doc.spans:
            if span.type == "PER" and "PERSON" in wanted:
                results.append(RecognizerResult("PERSON", span.start, span.stop, 0.9))
            elif span.type == "LOC" and "LOCATION" in wanted:
                start = span.start
                prefix = self._CITY_PREFIX.search(text[max(0, start - 12) : start])
                if prefix:
                    start -= len(prefix.group(0))
                results.append(RecognizerResult("LOCATION", start, span.stop, 0.9))
            elif span.type == "ORG" and "ORGANIZATION" in wanted:
                # Короткие служебные аббревиатуры (КП, ТЗ, CRM) не являются организациями.
                if not self._ORG_ABBR.fullmatch(text[span.start:span.stop].strip()):
                    results.append(RecognizerResult("ORGANIZATION", span.start, span.stop, 0.85))
        return results


def birth_date_recognizer() -> PatternRecognizer:
    """Dates/birth dates (RU formats)."""
    return PatternRecognizer(
        supported_entity="DATE_TIME",
        name="russian_birth_date_recognizer",
        supported_language="ru",
        patterns=[
            Pattern(
                name="birth_year",
                regex=r"(?<!\d)(?:19|20)\d{2}\s*(?:год(?:а)?\s+рождения|г\.?\s*р\.?|года|г\.)(?!\d)",
                score=0.95,
            ),
            Pattern(
                name="full_birth_date",
                regex=r"(?<!\d)(?:0?[1-9]|[12]\d|3[01])\.(?:0?[1-9]|1[0-2])\.(?:19|20)\d{2}(?!\d)",
                score=0.95,
            ),
        ],
    )


def company_name_recognizer() -> PatternRecognizer:
    """Company names: ООО/АО/ИП + quoted/plain name, and 'компания «...»'."""
    return PatternRecognizer(
        supported_entity="ORGANIZATION",
        name="russian_company_name_recognizer",
        supported_language="ru",
        patterns=[
            Pattern(
                name="legal_form_quoted",
                regex=r"(?<![A-Za-zА-Яа-яЁё0-9_])(?:ООО|ОАО|ЗАО|ПАО|АО|ИП)\s*[«\"'](?P<name>[^»\"'\n]{2,80})[»\"']",
                score=0.9,
            ),
            Pattern(
                name="legal_form_plain",
                regex=r"(?<![A-Za-zА-Яа-яЁё0-9_])(?:ООО|ОАО|ЗАО|ПАО|АО|ИП)\s+(?P<name>[A-Za-zА-ЯЁа-яё0-9][A-Za-zА-ЯЁа-яё0-9\-_. ]{1,60})",
                score=0.75,
            ),
            Pattern(
                name="company_keyword_quoted",
                regex=r"(?i)(?:компания|фирма|заказчик|исполнитель|подрядчик|поставщик)\s*[«\"'](?P<name>[^»\"'\n]{2,80})[»\"']",
                score=0.88,
            ),
            Pattern(
                name="quoted_after_company_word",
                regex=r"(?i)(?:компания|фирма)\s+(?P<name>[A-ZА-ЯЁ][A-Za-zА-ЯЁа-яё0-9\-]{2,60})",
                score=0.72,
            ),
        ],
    )


class Anonymizer:
    """Обезличивает текст и строит локальную таблицу соответствий."""

    _shared: "Anonymizer | None" = None

    def __new__(cls) -> "Anonymizer":
        # NER-модели тяжёлые и stateless — переиспользуем один экземпляр на процесс.
        if cls._shared is None:
            cls._shared = super().__new__(cls)
            cls._shared._initialized = False
        return cls._shared

    def __init__(self) -> None:
        if getattr(self, "_initialized", False):
            return
        self._initialized = True
        provider = NlpEngineProvider(
            nlp_configuration={
                "nlp_engine_name": "spacy",
                "models": [
                    {"lang_code": "en", "model_name": "en_core_web_sm"},
                    {"lang_code": "ru", "model_name": "en_core_web_sm"},
                ],
            }
        )
        self._analyzer = AnalyzerEngine(
            nlp_engine=provider.create_engine(),
            supported_languages=["en", "ru"],
        )
        # Английский NER ошибочно помечает русские имена как ORGANIZATION —
        # ответственность за русские сущности у Natasha.
        self._analyzer.registry.remove_recognizer("SpacyRecognizer")
        self._analyzer.registry.add_recognizer(RussianNerRecognizer())
        self._analyzer.registry.add_recognizer(birth_date_recognizer())
        self._analyzer.registry.add_recognizer(company_name_recognizer())

        self._engine = AnonymizerEngine()
        self._engine.add_anonymizer(MappingReplaceOperator)

    def anonymize(self, text: str, project_store: ProjectMappingStore | None = None) -> AnonymizationResult:
        results = self._analyzer.analyze(text=text, language="ru")
        entities = sorted({result.entity_type for result in results})

        counters: dict[str, int] = {}
        mapping: dict[str, str] = {}
        operators = {
            entity: OperatorConfig(
                "mapping_replace",
                {"counters": counters, "mapping": mapping, "project_store": project_store},
            )
            for entity in entities
        }
        result = self._engine.anonymize(text, results, operators=operators)

        return AnonymizationResult(text=result.text, mapping=mapping, entities=entities)

    @staticmethod
    def restore(anonymized_text: str, mapping: dict[str, str]) -> str:
        """Восстановить исходник по таблице соответствий (для проверки/аудита)."""
        restored = anonymized_text
        for placeholder, original in sorted(mapping.items(), key=lambda item: -len(item[0])):
            restored = restored.replace(placeholder, original)
        return restored
