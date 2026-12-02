"""Deterministic setting normalization, merging, and risk gating."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .errors import ValidationBlocked
from .models import ChangeSet, ProfileContext


def load_change_set(path: str | Path) -> ChangeSet:
    change_path = Path(path).expanduser().resolve()
    if not change_path.is_file():
        raise ValidationBlocked(
            "changes_file_not_found",
            f"Changes file was not found: {change_path}",
        )
    try:
        payload = json.loads(change_path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        raise ValidationBlocked(
            "invalid_changes_file",
            f"Changes file is not valid JSON: {exc}",
        ) from exc
    if not isinstance(payload, dict):
        raise ValidationBlocked(
            "invalid_changes_file",
            "The changes file must contain a JSON object.",
        )
    schema_version = payload.get("schema_version", 1)
    overrides = payload.get("overrides")
    if schema_version != 1:
        raise ValidationBlocked(
            "unsupported_changes_schema",
            f"Unsupported changes schema version: {schema_version}",
        )
    if not isinstance(overrides, dict) or not overrides:
        raise ValidationBlocked(
            "empty_overrides",
            "The changes file must contain a non-empty `overrides` object.",
        )
    assumptions = payload.get("assumptions", [])
    decision_summary = payload.get("decision_summary", [])
    if not isinstance(assumptions, list) or not all(isinstance(item, str) for item in assumptions):
        raise ValidationBlocked("invalid_assumptions", "`assumptions` must be an array of strings.")
    if not isinstance(decision_summary, list) or not all(
        isinstance(item, str) for item in decision_summary
    ):
        raise ValidationBlocked(
            "invalid_decision_summary",
            "`decision_summary` must be an array of strings.",
        )
    return ChangeSet(
        schema_version=1,
        overrides=overrides,
        assumptions=assumptions,
        decision_summary=decision_summary,
        source=payload.get("source"),
    )


def _format_number(value: float) -> str:
    if value == int(value):
        return str(int(value))
    return format(value, ".8g")


def _normalize_scalar(value: Any, current: Any = None) -> str:
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, (int, float)):
        rendered = _format_number(float(value))
    elif isinstance(value, str):
        rendered = value.strip()
        if not rendered:
            raise ValueError("empty setting value")
        if rendered.lower() in {"true", "false"} and current in {"0", "1", 0, 1}:
            return "1" if rendered.lower() == "true" else "0"
    else:
        raise TypeError(f"unsupported setting value type: {type(value).__name__}")
    if isinstance(current, str) and current.rstrip().endswith("%") and not rendered.endswith("%"):
        return f"{rendered}%"
    return rendered


def normalize_value(key: str, value: Any, current: Any = None) -> Any:
    """Preserve Creality's string/array value model while accepting JSON conveniences."""

    if isinstance(current, list):
        if not current:
            if isinstance(value, list):
                if not value:
                    raise ValidationBlocked(
                        "empty_array_setting",
                        f"Setting `{key}` cannot be set to an empty array.",
                    )
                return [_normalize_scalar(item) for item in value]
            return [_normalize_scalar(value)]
        if isinstance(value, list):
            if not value:
                raise ValidationBlocked(
                    "empty_array_setting",
                    f"Setting `{key}` cannot be set to an empty array.",
                )
            if len(value) == 1 and len(current) > 1:
                value = value * len(current)
            if len(value) != len(current):
                raise ValidationBlocked(
                    "array_length_mismatch",
                    f"Setting `{key}` expects {len(current)} values but received {len(value)}.",
                    details={"key": key, "expected": len(current), "received": len(value)},
                )
            return [
                _normalize_scalar(item, current[index] if index < len(current) else None)
                for index, item in enumerate(value)
            ]
        return [
            _normalize_scalar(value, current[index] if index < len(current) else None)
            for index in range(len(current))
        ]

    if isinstance(value, list):
        if not value:
            raise ValidationBlocked(
                "empty_array_setting",
                f"Setting `{key}` cannot be set to an empty array.",
            )
        normalized = [_normalize_scalar(item, current) for item in value]
        if len(set(normalized)) == 1:
            return normalized[0]
        raise ValidationBlocked(
            "array_for_scalar_setting",
            f"Setting `{key}` currently uses a scalar value, not a per-filament array.",
            details={"key": key, "received": value},
        )
    return _normalize_scalar(value, current)


def normalize_overrides(
    settings: dict[str, Any],
    overrides: dict[str, Any],
    known_keys: Iterable[str],
) -> dict[str, Any]:
    known = set(known_keys) | set(settings)
    normalized: dict[str, Any] = {}
    unknown: list[str] = []
    for raw_key, raw_value in overrides.items():
        key = str(raw_key).strip()
        if not key or key != raw_key:
            raise ValidationBlocked(
                "invalid_setting_key",
                f"Invalid setting key: {raw_key!r}",
            )
        if key not in known:
            unknown.append(key)
            continue
        try:
            normalized[key] = normalize_value(key, raw_value, settings.get(key))
        except (TypeError, ValueError) as exc:
            raise ValidationBlocked(
                "invalid_setting_value",
                f"Setting `{key}` has an invalid value: {exc}",
                details={"key": key, "value": raw_value},
            ) from exc
    if unknown:
        raise ValidationBlocked(
            "unknown_setting_keys",
            "One or more settings are not present in Creality Print's known profile model.",
            details={"keys": sorted(unknown)},
        )
    return normalized


def apply_overrides(settings: dict[str, Any], overrides: dict[str, Any]) -> dict[str, Any]:
    resolved = dict(settings)
    for key, value in overrides.items():
        resolved[key] = value
    return resolved


_RISK_RULES: tuple[tuple[str, str], ...] = (
    ("temperature", "temperature"),
    ("volumetric", "flow"),
    ("flow", "flow"),
    ("pressure_advance", "flow_calibration"),
    ("z_offset", "z_offset"),
    ("gcode", "custom_gcode"),
    ("machine_max_", "machine_limit"),
    ("machine_min_", "machine_limit"),
    ("acceleration", "machine_limit"),
)


def risk_categories(key: str) -> list[str]:
    lower = key.lower()
    return sorted({category for token, category in _RISK_RULES if token in lower})


def risky_changes(
    settings: dict[str, Any],
    overrides: dict[str, Any],
) -> list[dict[str, Any]]:
    risks: list[dict[str, Any]] = []
    for key in sorted(overrides):
        if settings.get(key) == overrides[key]:
            continue
        categories = risk_categories(key)
        if categories:
            risks.append(
                {
                    "key": key,
                    "from": settings.get(key),
                    "to": overrides[key],
                    "categories": categories,
                }
            )
    return risks


def risk_token(
    source_sha256: str,
    overrides: dict[str, Any],
    risks: list[dict[str, Any]],
) -> str:
    payload = {
        "schema_version": 1,
        "source_sha256": source_sha256,
        "risk_changes": [
            {
                "key": item["key"],
                "from": item.get("from"),
                "to": item.get("to"),
            }
            for item in risks
        ],
    }
    canonical = json.dumps(
        payload,
        ensure_ascii=True,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()[:24].upper()


def merge_override_layers(
    layers: Iterable[dict[str, Any]],
) -> dict[str, Any]:
    merged: dict[str, Any] = {}
    for layer in layers:
        merged.update(layer)
    return merged


@dataclass(frozen=True)
class ChangeEvidence:
    key: str
    old: Any
    new: Any
    risk_categories: list[str]

    def as_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "old": self.old,
            "new": self.new,
            "risk_categories": self.risk_categories,
        }


def build_change_evidence(
    settings: dict[str, Any],
    overrides: dict[str, Any],
) -> list[ChangeEvidence]:
    result: list[ChangeEvidence] = []
    for key in sorted(overrides):
        old = settings.get(key)
        new = overrides[key]
        if old == new:
            continue
        result.append(
            ChangeEvidence(
                key=key,
                old=old,
                new=new,
                risk_categories=risk_categories(key),
            )
        )
    return result


def _expanded_values(value: Any, count: int) -> list[Any]:
    if isinstance(value, list):
        if not value:
            return [None] * count
        if len(value) == count:
            return value
        if len(value) == 1:
            return value * count
        return value[:count] + [None] * max(0, count - len(value))
    return [value] * count


def add_ui_difference_annotation(
    settings: dict[str, Any],
    resolved_settings: dict[str, Any],
    overrides: dict[str, Any],
    profiles: ProfileContext,
) -> dict[str, Any]:
    """Publish changed keys through Creality Print's UI compatibility table.

    The headless slicer reads project_settings.config directly, while the
    Creality Print GUI uses different_settings_to_system to decide which values
    are project overrides instead of the installed system preset.
    """

    filament_names = settings.get("filament_settings_id", [])
    filament_count = len(filament_names) if isinstance(filament_names, list) else 1
    filament_count = max(1, filament_count)
    required_length = filament_count + 2
    existing = settings.get("different_settings_to_system")
    existing_entries = existing if isinstance(existing, list) else []
    sections: list[set[str]] = [set() for _ in range(required_length)]
    for index, entry in enumerate(existing_entries[:required_length]):
        if isinstance(entry, str):
            sections[index].update(item for item in entry.split(";") if item)

    process_keys = set(profiles.process.values) if profiles.process else set()
    machine_keys = set(profiles.machine.values) if profiles.machine else set()
    filament_keys = [
        set(profile.values)
        for profile in profiles.filaments
    ]

    for key in sorted(overrides):
        if settings.get(key) == resolved_settings.get(key):
            continue
        if key in process_keys:
            sections[0].add(key)
            continue
        if key in machine_keys:
            sections[1].add(key)
            continue
        belongs_to_filament = any(key in keys for keys in filament_keys)
        if belongs_to_filament:
            resolved_values = _expanded_values(resolved_settings.get(key), filament_count)
            for index in range(filament_count):
                profile_values = (
                    profiles.filaments[index].values
                    if index < len(profiles.filaments)
                    else {}
                )
                baseline = _expanded_values(profile_values.get(key), filament_count)[index]
                if resolved_values[index] != baseline:
                    sections[index + 2].add(key)
            continue
        sections[0].add(key)

    annotation = [";".join(sorted(items)) for items in sections]
    if existing is not None or any(annotation):
        result = dict(resolved_settings)
        result["different_settings_to_system"] = annotation
        return result
    return resolved_settings

