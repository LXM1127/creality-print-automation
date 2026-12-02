"""Discover Creality Print, its data directory, and installed profiles."""

from __future__ import annotations

import json
import os
import re
from collections.abc import Iterable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from .errors import EnvironmentProblem
from .models import ActivePresetNames, InstallInfo, ProfileContext, ResolvedProfile
from .versioning import (
    CrealityVersion,
    VersionIdentity,
    VersionSelector,
    build_version_identity,
    load_compatibility_manifest,
)


@dataclass(frozen=True)
class _InstallCandidate:
    executable: Path
    registry_version: str | None
    source: str


@dataclass(frozen=True)
class _DataDirCandidate:
    path: Path
    config: dict[str, Any] | None
    version: CrealityVersion | None


def _parse_conf_json(path: Path) -> dict[str, Any]:
    text = path.read_text(encoding="utf-8", errors="replace")
    checksum = text.rfind("# MD5 checksum")
    if checksum >= 0:
        text = text[:checksum]
    return json.loads(text)


def _clean_exe_path(value: str | None) -> Path | None:
    if not value:
        return None
    quoted = re.search(r'"([^"]+\.exe)"', value, flags=re.IGNORECASE)
    if quoted:
        return Path(quoted.group(1))
    before_comma = value.split(",", 1)[0].strip().strip('"')
    if before_comma.lower().endswith(".exe"):
        return Path(before_comma)
    return None


def _registry_candidates() -> list[_InstallCandidate]:
    if os.name != "nt":
        return []
    import winreg

    roots = [
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
    ]
    results: list[_InstallCandidate] = []
    for hive, root in roots:
        try:
            root_key = winreg.OpenKey(hive, root)
        except OSError:
            continue
        with root_key:
            index = 0
            while True:
                try:
                    child_name = winreg.EnumKey(root_key, index)
                except OSError:
                    break
                index += 1
                try:
                    with winreg.OpenKey(root_key, child_name) as child:
                        display_name = str(winreg.QueryValueEx(child, "DisplayName")[0])
                        if "creality print" not in display_name.lower():
                            continue
                        display_version = None
                        try:
                            display_version = str(
                                winreg.QueryValueEx(child, "DisplayVersion")[0]
                            )
                        except OSError:
                            pass
                        for value_name in ("DisplayIcon", "InstallLocation"):
                            try:
                                raw_value = str(winreg.QueryValueEx(child, value_name)[0])
                            except OSError:
                                continue
                            candidate = _clean_exe_path(raw_value)
                            if candidate:
                                results.append(
                                    _InstallCandidate(candidate, display_version, "registry")
                                )
                                break
                            possible = Path(raw_value.strip('"'))
                            if possible.suffix.lower() != ".exe":
                                possible = possible / "CrealityPrint.exe"
                            if possible.is_file():
                                results.append(
                                    _InstallCandidate(possible, display_version, "registry")
                                )
                                break
                except OSError:
                    continue
    return results


def _glob_candidates() -> list[_InstallCandidate]:
    roots = [
        os.environ.get("ProgramFiles"),
        os.environ.get("ProgramFiles(x86)"),
        (
            str(Path(os.environ["LOCALAPPDATA"]) / "Programs")
            if os.environ.get("LOCALAPPDATA")
            else None
        ),
    ]
    results: list[_InstallCandidate] = []
    for root in filter(None, roots):
        creality = Path(root) / "Creality"
        if not creality.is_dir():
            continue
        results.extend(
            _InstallCandidate(path, None, "standard_location")
            for path in creality.glob("Creality Print*/CrealityPrint.exe")
        )
    return results


def _executable_build(path: Path) -> int | None:
    """Read the build component from a Windows executable version resource."""

    if os.name != "nt":
        return None
    import ctypes
    from ctypes import wintypes

    class FixedFileInfo(ctypes.Structure):
        _fields_ = [
            ("signature", wintypes.DWORD),
            ("struct_version", wintypes.DWORD),
            ("file_version_ms", wintypes.DWORD),
            ("file_version_ls", wintypes.DWORD),
            ("product_version_ms", wintypes.DWORD),
            ("product_version_ls", wintypes.DWORD),
            ("file_flags_mask", wintypes.DWORD),
            ("file_flags", wintypes.DWORD),
            ("file_os", wintypes.DWORD),
            ("file_type", wintypes.DWORD),
            ("file_subtype", wintypes.DWORD),
            ("file_date_ms", wintypes.DWORD),
            ("file_date_ls", wintypes.DWORD),
        ]

    version = ctypes.WinDLL("version", use_last_error=True)
    version.GetFileVersionInfoSizeW.argtypes = [
        wintypes.LPCWSTR,
        ctypes.POINTER(wintypes.DWORD),
    ]
    version.GetFileVersionInfoSizeW.restype = wintypes.DWORD
    version.GetFileVersionInfoW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.c_void_p,
    ]
    version.GetFileVersionInfoW.restype = wintypes.BOOL
    version.VerQueryValueW.argtypes = [
        ctypes.c_void_p,
        wintypes.LPCWSTR,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(wintypes.UINT),
    ]
    version.VerQueryValueW.restype = wintypes.BOOL

    ignored = wintypes.DWORD()
    size = version.GetFileVersionInfoSizeW(str(path), ctypes.byref(ignored))
    if not size:
        return None
    buffer = ctypes.create_string_buffer(size)
    if not version.GetFileVersionInfoW(str(path), 0, size, buffer):
        return None
    value = ctypes.c_void_p()
    length = wintypes.UINT()
    if not version.VerQueryValueW(
        buffer,
        "\\",
        ctypes.byref(value),
        ctypes.byref(length),
    ):
        return None
    if not value.value or length.value < ctypes.sizeof(FixedFileInfo):
        return None
    fixed = ctypes.cast(value, ctypes.POINTER(FixedFileInfo)).contents
    build = int(fixed.file_version_ls >> 16)
    if build:
        return build

    translation_ptr = ctypes.c_void_p()
    translation_length = wintypes.UINT()
    if not version.VerQueryValueW(
        buffer,
        "\\VarFileInfo\\Translation",
        ctypes.byref(translation_ptr),
        ctypes.byref(translation_length),
    ):
        return None
    if not translation_ptr.value or translation_length.value < 4:
        return None
    translations = ctypes.cast(
        translation_ptr,
        ctypes.POINTER(wintypes.DWORD),
    )
    language = translations[0] & 0xFFFF
    codepage = translations[0] >> 16
    for key in ("ProductVersion", "FileVersion"):
        query = f"\\StringFileInfo\\{language:04x}{codepage:04x}\\{key}"
        string_ptr = ctypes.c_void_p()
        string_length = wintypes.UINT()
        if not version.VerQueryValueW(
            buffer,
            query,
            ctypes.byref(string_ptr),
            ctypes.byref(string_length),
        ):
            continue
        if not string_ptr.value:
            continue
        text = ctypes.wstring_at(string_ptr.value, string_length.value).strip("\0 ")
        numbers = [int(item) for item in re.findall(r"\d+", text)]
        if numbers:
            return numbers[-1]
    return None


def _data_dir_candidates(explicit: str | Path | None = None) -> list[_DataDirCandidate]:
    if explicit:
        path = Path(explicit).expanduser().resolve()
        conf = path / "Creality.conf"
        if not path.is_dir() or not conf.is_file():
            raise EnvironmentProblem(
                "creality_data_dir_invalid",
                "The explicit Creality Print data directory must contain Creality.conf.",
                details={"data_dir": str(path)},
            )
        paths = [path]
    else:
        appdata = os.environ.get("APPDATA")
        if not appdata:
            return []
        root = Path(appdata) / "Creality" / "Creality Print"
        if not root.is_dir():
            return []
        paths = [conf.parent for conf in root.glob("*/Creality.conf")]

    candidates: list[_DataDirCandidate] = []
    for path in paths:
        conf = path / "Creality.conf"
        parsed = None
        try:
            parsed = _parse_conf_json(conf)
        except (OSError, ValueError, json.JSONDecodeError):
            pass
        header = str((parsed or {}).get("header", ""))
        candidates.append(
            _DataDirCandidate(
                path=path,
                config=parsed,
                version=CrealityVersion.parse(header),
            )
        )
    return candidates


def _select_data_dir(
    candidates: list[_DataDirCandidate],
    identity: VersionIdentity,
    *,
    explicit: bool,
) -> tuple[_DataDirCandidate | None, str | None]:
    base = identity.version
    if base is None:
        return None, None
    matching = [
        item
        for item in candidates
        if item.version is not None
        and (
            item.version.major,
            item.version.minor,
            item.version.patch,
        )
        == (base.major, base.minor, base.patch)
    ]
    if explicit:
        if not candidates:
            return None, None
        item = candidates[0]
        if item in matching:
            return item, "manual_exact"
        return item, "manual_mismatch"
    if not matching:
        return None, None

    def score(item: _DataDirCandidate) -> tuple[int, float]:
        parsed = item.config or {}
        app = parsed.get("app")
        preset_folder = app.get("preset_folder") if isinstance(app, dict) else None
        has_presets = int(
            bool(
                preset_folder
                and (item.path / "user" / str(preset_folder)).is_dir()
            )
        )
        try:
            modified = (item.path / "Creality.conf").stat().st_mtime
        except OSError:
            modified = 0.0
        return has_presets, modified

    return max(matching, key=score), "exact"


def _preset_folder(config: dict[str, Any] | None) -> str | None:
    app = (config or {}).get("app")
    value = app.get("preset_folder") if isinstance(app, dict) else None
    return str(value) if value else None


def _build_install(
    candidate: _InstallCandidate,
    data_dirs: list[_DataDirCandidate],
    *,
    explicit_data_dir: bool,
    selection_reason: str | None = None,
) -> InstallInfo:
    data_dir = None
    match = None
    config = None
    header_version = None

    preliminary = build_version_identity(
        registry_version=candidate.registry_version,
        config_header=None,
        executable_build=_executable_build(candidate.executable),
    )
    if (
        preliminary.version is None
        and explicit_data_dir
        and data_dirs
        and data_dirs[0].version is not None
    ):
        preliminary = VersionIdentity(
            version=data_dirs[0].version,
            status="partial",
            reason="The explicit data directory supplied the base version.",
            sources={"config_header_version": data_dirs[0].version.full},
        )
    data_dir_candidate, match = _select_data_dir(
        data_dirs, preliminary, explicit=explicit_data_dir
    )
    if data_dir_candidate:
        data_dir = data_dir_candidate.path
        config = data_dir_candidate.config
        header_version = (
            str((config or {}).get("header", "")) if config is not None else None
        )

    identity = build_version_identity(
        registry_version=candidate.registry_version,
        config_header=header_version,
        executable_build=_executable_build(candidate.executable),
    )
    if data_dir_candidate is not None and preliminary.version is None:
        data_dir_candidate, match = _select_data_dir(
            data_dirs,
            identity,
            explicit=explicit_data_dir,
        )
        if data_dir_candidate:
            data_dir = data_dir_candidate.path
            config = data_dir_candidate.config

    manifest = load_compatibility_manifest()
    compatibility = manifest.classify(identity)
    profiles_dir = data_dir / "system" / "Creality" if data_dir else None
    resources_dir = candidate.executable.parent / "resources"
    return InstallInfo(
        executable=candidate.executable,
        version=identity.base_version,
        display_version=candidate.registry_version or identity.base_version,
        data_dir=data_dir,
        profiles_dir=profiles_dir,
        resources_dir=resources_dir if resources_dir.is_dir() else None,
        preset_folder=_preset_folder(config),
        full_version=identity.full_version,
        build=identity.build,
        identity_status=identity.status,
        identity_reason=identity.reason,
        version_sources=identity.sources,
        compatibility=compatibility.status,
        compatibility_rule=compatibility.rule_id,
        compatibility_reason=compatibility.reason,
        requires_probe=compatibility.requires_probe,
        data_dir_match=match,
        selection_reason=selection_reason,
        manifest=manifest.summary(),
    )


def list_installations(
    exe_path: str | Path | None = None,
    *,
    data_dir: str | Path | None = None,
) -> list[InstallInfo]:
    """Return every discoverable Creality Print installation."""

    explicit = exe_path or os.environ.get("CREALITY_PRINT_EXE")
    data_dir_value = data_dir or os.environ.get("CREALITY_PRINT_DATA_DIR")
    data_dirs = _data_dir_candidates(data_dir_value)
    if explicit:
        explicit_path = Path(explicit).expanduser().resolve()
        registry_match = next(
            (
                item
                for item in _registry_candidates()
                if item.executable.expanduser().resolve() == explicit_path
            ),
            None,
        )
        candidates = [
            _InstallCandidate(
                explicit_path,
                registry_match.registry_version if registry_match else None,
                "explicit",
            )
        ]
    else:
        candidates = [*_registry_candidates(), *_glob_candidates()]

    unique: dict[str, _InstallCandidate] = {}
    for candidate in candidates:
        try:
            resolved = candidate.executable.expanduser().resolve()
        except OSError:
            continue
        if not resolved.is_file():
            continue
        key = str(resolved).lower()
        existing = unique.get(key)
        if existing is None or (
            existing.registry_version is None and candidate.registry_version is not None
        ):
            unique[key] = _InstallCandidate(
                executable=resolved,
                registry_version=candidate.registry_version,
                source=candidate.source,
            )

    installs = [
        _build_install(
            candidate,
            data_dirs,
            explicit_data_dir=bool(data_dir_value),
        )
        for candidate in unique.values()
    ]
    return sorted(
        installs,
        key=lambda install: (
            CrealityVersion.parse(install.full_version or install.version)
            or CrealityVersion(0, 0, 0)
        ).sort_key,
        reverse=True,
    )


def discover_installations(
    exe_path: str | Path | None = None,
    *,
    requested_version: str | None = None,
    data_dir: str | Path | None = None,
    allow_empty_selection: bool = False,
) -> tuple[list[InstallInfo], InstallInfo | None, str | None]:
    """Discover installations and apply explicit or highest-compatible selection."""

    explicit_exe = exe_path or os.environ.get("CREALITY_PRINT_EXE")
    selector_value = requested_version or os.environ.get("CREALITY_PRINT_VERSION")
    selector = VersionSelector.parse(selector_value) if selector_value else None
    installs = list_installations(explicit_exe, data_dir=data_dir)
    if not installs:
        raise EnvironmentProblem(
            "creality_print_not_found",
            "Creality Print was not found. Install Creality Print 7.x or set "
            "CREALITY_PRINT_EXE to CrealityPrint.exe.",
        )

    if explicit_exe and selector is not None:
        explicit_install = installs[0]
        explicit_version = CrealityVersion.parse(
            explicit_install.full_version or explicit_install.version
        )
        if not selector.matches(explicit_version):
            raise EnvironmentProblem(
                "selector_conflict",
                "The explicit executable and requested Creality Print version do not match.",
                details={
                    "requested_version": selector.text,
                    "selected": explicit_install.as_dict(),
                },
            )

    if selector is not None:
        matching = [
            install
            for install in installs
            if selector.matches(
                CrealityVersion.parse(install.full_version or install.version)
            )
        ]
        if not matching:
            raise EnvironmentProblem(
                "requested_version_not_found",
                f"No installed Creality Print version matches {selector.text}.",
                details={
                    "requested_version": selector.text,
                    "instances": [install.as_dict() for install in installs],
                },
            )
        selected = matching[0]
        reason = "explicit_executable_or_version"
    elif explicit_exe:
        selected = installs[0]
        reason = "explicit_executable"
    else:
        compatible = [install for install in installs if install.compatibility != "unsupported"]
        if not compatible:
            if allow_empty_selection:
                return installs, None, "no_compatible_install"
            raise EnvironmentProblem(
                "creality_print_no_compatible_install",
                "No installed Creality Print 7.x version is compatible with this Skill.",
                details={"instances": [install.as_dict() for install in installs]},
            )
        selected = compatible[0]
        reason = "highest_compatible"

    selected = replace(selected, selection_reason=reason)
    return installs, selected, reason


def discover_install(
    exe_path: str | Path | None = None,
    *,
    requested_version: str | None = None,
    data_dir: str | Path | None = None,
) -> InstallInfo:
    """Find Creality Print without modifying any application configuration."""

    _, selected, _ = discover_installations(
        exe_path,
        requested_version=requested_version,
        data_dir=data_dir,
    )
    if selected is None:
        raise EnvironmentProblem(
            "creality_print_not_found",
            "Creality Print could not be selected.",
        )
    return selected


def _as_name_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, list):
        return [str(item) for item in value if item]
    return [str(value)] if value else []


class ProfileResolver:
    """Resolve the subset of installed profiles named by a 3MF project."""

    def __init__(self, install: InstallInfo):
        if not install.profiles_dir or not install.data_dir:
            raise EnvironmentProblem(
                "creality_profiles_not_found",
                "Creality Print profile data was not found.",
                details={"executable": str(install.executable)},
            )
        self.install = install
        self._cache: dict[tuple[str, str], tuple[Path | None, dict[str, Any], list[str]]] = {}

    def _search_dirs(self, kind: str) -> list[Path]:
        install = self.install
        dirs: list[Path] = []
        if install.data_dir and install.preset_folder:
            dirs.append(install.data_dir / "user" / install.preset_folder / kind)
        if install.profiles_dir:
            dirs.append(install.profiles_dir / kind)
        return [path for path in dirs if path.is_dir()]

    def _load_named(self, kind: str, name: str) -> tuple[Path | None, dict[str, Any]]:
        for directory in self._search_dirs(kind):
            direct = directory / f"{name}.json"
            candidates = [direct] if direct.is_file() else []
            if not candidates:
                candidates = list(directory.glob("*.json"))
            for path in candidates:
                try:
                    values = json.loads(path.read_text(encoding="utf-8-sig"))
                except (OSError, ValueError, json.JSONDecodeError):
                    continue
                if not isinstance(values, dict):
                    continue
                if str(values.get("name", path.stem)) == name:
                    return path, values
        return None, {}

    def resolve(self, kind: str, name: str, _seen: Iterable[str] = ()) -> ResolvedProfile | None:
        seen = list(_seen)
        if name in seen:
            raise EnvironmentProblem(
                "profile_inheritance_cycle",
                f"Profile inheritance cycle detected for {kind}: {name}.",
                details={"chain": [*seen, name]},
            )
        cache_key = (kind, name)
        if cache_key not in self._cache:
            path, values = self._load_named(kind, name)
            self._cache[cache_key] = (path, values, [name])
        path, values, _chain = self._cache[cache_key]
        if not values:
            return None

        parent_name = values.get("inherits")
        merged: dict[str, Any] = {}
        inheritance: list[str] = []
        if parent_name:
            parent = self.resolve(kind, str(parent_name), [*seen, name])
            if parent:
                merged.update(parent.values)
                inheritance.extend(parent.inheritance)
        merged.update(values)
        inheritance.append(name)
        return ResolvedProfile(
            kind=kind,
            name=name,
            source_path=path,
            values=merged,
            inheritance=inheritance,
        )


def resolve_project_profiles(
    settings: dict[str, Any],
    install: InstallInfo,
) -> ProfileContext:
    resolver = ProfileResolver(install)
    machine_name = settings.get("printer_settings_id")
    process_name = settings.get("default_print_profile")
    filament_names = _as_name_list(settings.get("filament_settings_id"))
    missing: list[str] = []

    machine = resolver.resolve("machine", str(machine_name)) if machine_name else None
    process = resolver.resolve("process", str(process_name)) if process_name else None
    filaments = [resolver.resolve("filament", name) for name in filament_names]

    if not machine_name:
        missing.append("printer_settings_id")
    elif machine is None:
        missing.append(f"machine:{machine_name}")
    if not process_name:
        missing.append("default_print_profile")
    elif process is None:
        missing.append(f"process:{process_name}")
    if not filament_names:
        missing.append("filament_settings_id")
    for name, profile in zip(filament_names, filaments):
        if profile is None:
            missing.append(f"filament:{name}")

    resolved_filaments: list[ResolvedProfile] = []
    seen_filaments: set[tuple[str, str]] = set()
    for profile in filaments:
        if profile is None:
            continue
        key = (profile.name, str(profile.source_path))
        if key not in seen_filaments:
            seen_filaments.add(key)
            resolved_filaments.append(profile)

    return ProfileContext(
        machine=machine,
        process=process,
        filaments=resolved_filaments,
        requested_machine=str(machine_name) if machine_name else None,
        requested_process=str(process_name) if process_name else None,
        requested_filaments=filament_names,
        missing=missing,
    )


def _walk_config_keys(value: Any, output: set[str]) -> None:
    if isinstance(value, dict):
        key = value.get("key")
        if isinstance(key, str):
            output.add(key)
        for child in value.values():
            _walk_config_keys(child, output)
    elif isinstance(value, list):
        for child in value:
            _walk_config_keys(child, output)


def collect_known_keys(install: InstallInfo, profiles: ProfileContext) -> set[str]:
    """Collect keys from profiles, the process template, and the UI config."""

    keys: set[str] = set()
    for profile in [profiles.machine, profiles.process, *profiles.filaments]:
        if profile:
            keys.update(str(key) for key in profile.values)

    resources = install.resources_dir
    if resources:
        template = (
            resources
            / "profiles_template"
            / "Template"
            / "process"
            / "process template.json"
        )
        if template.is_file():
            try:
                value = json.loads(template.read_text(encoding="utf-8-sig"))
                if isinstance(value, dict):
                    keys.update(str(key) for key in value)
            except (OSError, ValueError, json.JSONDecodeError):
                pass

        ui_config = resources / "images" / "process" / "ProcessConfig.json"
        if ui_config.is_file():
            try:
                value = json.loads(ui_config.read_text(encoding="utf-8-sig"))
                _walk_config_keys(value, keys)
            except (OSError, ValueError, json.JSONDecodeError):
                pass
    return keys


def load_active_preset_names(install: InstallInfo) -> ActivePresetNames:
    if not install.data_dir:
        raise EnvironmentProblem(
            "creality_active_profile_missing",
            "The active Creality Print profile set could not be located.",
        )
    conf_path = install.data_dir / "Creality.conf"
    if not conf_path.is_file():
        raise EnvironmentProblem(
            "creality_config_missing",
            f"Creality Print configuration was not found: {conf_path}",
        )
    try:
        config = _parse_conf_json(conf_path)
        presets = config.get("presets")
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        raise EnvironmentProblem(
            "creality_config_invalid",
            f"Creality Print configuration is invalid: {exc}",
        ) from exc
    if not isinstance(presets, dict):
        raise EnvironmentProblem(
            "creality_active_profile_missing",
            "Creality Print does not expose an active machine/process/filament preset.",
        )
    machine = presets.get("machine")
    process = presets.get("process")
    filaments = _as_name_list(presets.get("filaments"))
    if not machine or not process or not filaments:
        raise EnvironmentProblem(
            "creality_active_profile_incomplete",
            "Active machine, process, and filament presets are all required.",
            details={"presets": presets},
        )
    return ActivePresetNames(str(machine), str(process), filaments)


def resolve_active_profiles(
    install: InstallInfo,
) -> tuple[ActivePresetNames, ProfileContext]:
    names = load_active_preset_names(install)
    settings = {
        "printer_settings_id": names.machine,
        "default_print_profile": names.process,
        "filament_settings_id": names.filaments,
    }
    profiles = resolve_project_profiles(settings, install)
    if profiles.missing:
        raise EnvironmentProblem(
            "creality_active_profile_unresolved",
            "One or more active Creality Print profiles could not be resolved.",
            details={"missing": profiles.missing},
        )
    return names, profiles


_PROFILE_METADATA_KEYS = {
    "type",
    "from",
    "name",
    "inherits",
    "instantiation",
    "setting_id",
    "filament_id",
    "compatible_printers",
    "compatible_printers_condition",
    "printer_model",
}

_PER_FILAMENT_KEYS = {
    "activate_air_filtration",
    "activate_chamber_layer",
    "activate_chamber_temp_control",
    "additional_cooling_fan_speed",
    "chamber_temperature",
    "close_fan_the_first_x_layers",
    "complete_print_exhaust_fan_speed",
    "cool_cds_fan_start_at_height",
    "cool_plate_temp",
    "cool_plate_temp_initial_layer",
    "cool_special_cds_fan_speed",
    "customized_plate_temp",
    "customized_plate_temp_initial_layer",
    "default_filament_colour",
    "deretraction_speed",
    "during_print_exhaust_fan_speed",
    "enable_overhang_bridge_fan",
    "enable_pressure_advance",
    "enable_special_area_additional_cooling_fan",
    "eng_plate_temp",
    "eng_plate_temp_initial_layer",
    "epoxy_resin_plate_temp",
    "epoxy_resin_plate_temp_initial_layer",
    "fan_cooling_layer_time",
    "fan_max_speed",
    "fan_min_speed",
    "full_fan_speed_layer",
    "hot_plate_temp",
    "hot_plate_temp_initial_layer",
    "material_flow_dependent_temperature",
    "nozzle_temperature",
    "nozzle_temperature_initial_layer",
    "nozzle_temperature_range_high",
    "nozzle_temperature_range_low",
    "overhang_fan_speed",
    "overhang_fan_threshold",
    "pressure_advance",
    "reduce_fan_stop_start_freq",
    "required_nozzle_HRC",
    "slow_down_for_layer_cooling",
    "slow_down_layer_time",
    "slow_down_min_speed",
    "support_material_interface_fan_speed",
    "temperature_vitrification",
    "textured_plate_temp",
    "textured_plate_temp_initial_layer",
}


def _profile_filament_value(value: Any) -> Any:
    if isinstance(value, list):
        if not value:
            return ""
        return value[0]
    return value


def build_project_settings_from_profiles(
    names: ActivePresetNames,
    profiles: ProfileContext,
) -> dict[str, Any]:
    if not profiles.machine or not profiles.process or not profiles.filaments:
        raise EnvironmentProblem(
            "creality_profiles_incomplete",
            "The active Creality profiles are incomplete.",
        )
    settings = dict(profiles.process.values)
    settings.update(profiles.machine.values)

    filament_values: dict[str, list[Any]] = {}
    for profile in profiles.filaments:
        for key, value in profile.values.items():
            filament_values.setdefault(key, []).append(_profile_filament_value(value))
    for key, values in filament_values.items():
        should_expand = (
            key in _PER_FILAMENT_KEYS
            or key.startswith("filament_")
            or any(value != values[0] for value in values[1:])
        )
        if should_expand:
            settings[key] = values
        elif key not in settings:
            settings[key] = values[0]

    for key in _PROFILE_METADATA_KEYS:
        settings.pop(key, None)

    printable_area = settings.get("printable_area")
    if isinstance(printable_area, str):
        settings["printable_area"] = [
            item.strip() for item in printable_area.split(",") if item.strip()
        ]
    bed_exclude = settings.get("bed_exclude_area")
    if isinstance(bed_exclude, str):
        settings["bed_exclude_area"] = [
            item.strip() for item in bed_exclude.split(",") if item.strip()
        ]
    for key in ("machine_min_extruding_rate", "machine_min_travel_rate"):
        value = settings.get(key)
        if isinstance(value, str) and "," in value:
            settings[key] = [item.strip() for item in value.split(",")]

    settings.update(
        {
            "printer_settings_id": names.machine,
            "print_settings_id": names.process,
            "default_print_profile": names.process,
            "filament_settings_id": list(names.filaments),
            "different_settings_to_system": [""] * (len(names.filaments) + 2),
            "time_lapse_gcode": settings.get("time_lapse_gcode", ""),
            "notes": settings.get("notes", ""),
        }
    )
    return settings

