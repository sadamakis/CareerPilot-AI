"""Loads and validates scoring rules, merged with a candidate's overrides."""

from __future__ import annotations

import re
from functools import lru_cache
from importlib.resources import files

import yaml
from pydantic import Field, field_validator, model_validator

from careerpilot.schemas import Match, Model


class TitleLevel(Model):
    level: str
    pattern: str


class Leadership(Model):
    signals_needed: int = Field(ge=1)
    title_level: str
    individual_below: str
    signals: dict[str, str]
    individual_signals: dict[str, str]


class Caps(Model):
    blocked: float
    mandatory_missing: float


class RecommendationBands(Model):
    strong: float
    good: float
    possible: float
    strong_minimum_confidence: float

    @model_validator(mode="after")
    def _ordered(self) -> RecommendationBands:
        if not 100 >= self.strong >= self.good >= self.possible >= 0:
            raise ValueError("strong, good and possible must go down in this order, from 100 to 0")
        return self


class ScoringConfig(Model):
    weights: dict[str, float]
    unknown_score: float = Field(ge=0, le=1)
    incomplete_description_factor: float = Field(ge=0, le=1)
    caps: Caps
    recommendation: RecommendationBands
    requirement_credit: dict[Match, float]
    levels: list[str]
    title_levels: list[TitleLevel]
    default_level: str
    leadership: Leadership
    degrees: dict[str, str]
    countries: list[str]
    annual_hours: float = Field(gt=0)
    annual_days: float = Field(gt=0)

    @field_validator("weights")
    @classmethod
    def _known_weights(cls, weights: dict[str, float]) -> dict[str, float]:
        if unknown := set(weights) - set(_default_data()["weights"]):
            raise ValueError(f"unknown dimensions: {sorted(unknown)}")
        if any(w < 0 for w in weights.values()) or not sum(weights.values()):
            raise ValueError("weights must be non-negative and not all zero")
        return weights

    @model_validator(mode="after")
    def _consistent(self) -> ScoringConfig:
        used = {t.level for t in self.title_levels}
        used |= {self.default_level, self.leadership.title_level, self.leadership.individual_below}
        if unknown := used - set(self.levels):
            raise ValueError(f"levels not defined: {sorted(unknown)}")
        patterns = [t.pattern for t in self.title_levels]
        patterns += [*self.leadership.signals.values(), *self.degrees.values()]
        for pattern in patterns + list(self.leadership.individual_signals.values()):
            try:
                re.compile(pattern)
            except re.error as error:
                raise ValueError(f"invalid pattern {pattern!r}: {error}") from error
        return self

    def rank(self, level: str) -> int:
        if level not in self.levels:
            raise ValueError(f"Unknown level {level!r}. Use one of: {', '.join(self.levels)}")
        return self.levels.index(level)


def read_default(name: str) -> dict:
    return yaml.safe_load(
        files("careerpilot").joinpath("defaults", name).read_text(encoding="utf-8")
    )


@lru_cache
def _default_data() -> dict:
    return read_default("scoring.yaml")


def _merge(base: dict, override: dict) -> dict:
    merged = dict(base)
    for key, value in override.items():
        both_maps = isinstance(value, dict) and isinstance(base.get(key), dict)
        merged[key] = _merge(base[key], value) if both_maps else value
    return merged


def load_scoring(overrides: dict | None = None) -> ScoringConfig:
    return ScoringConfig.model_validate(_merge(_default_data(), overrides or {}))


class Taxonomy:
    def __init__(self, data: dict):
        self.case_sensitive = set(data["case_sensitive"])
        self.certifications: list[str] = data["certifications"]
        self.terms: dict[str, list[str]] = {}
        self.group_of: dict[str, str] = {}
        for group, entries in data["groups"].items():
            for entry in entries:
                name, aliases = (
                    next(iter(entry.items())) if isinstance(entry, dict) else (entry, [])
                )
                self.terms[name] = [name, *aliases]
                self.group_of[name] = group
        self._lookup = {t.lower(): name for name, terms in self.terms.items() for t in terms}

    def canonical(self, term: str) -> str:
        return self._lookup.get(term.strip().lower(), term.strip())


@lru_cache
def load_taxonomy() -> Taxonomy:
    return Taxonomy(read_default("taxonomy.yaml"))
