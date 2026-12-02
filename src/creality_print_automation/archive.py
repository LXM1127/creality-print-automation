"""Safe 3MF inspection, JSON persistence, and atomic project rewriting."""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any

from .errors import ValidationBlocked
from .models import ProjectDocument

PROJECT_SETTINGS_MEMBER = "Metadata/project_settings.config"
MODEL_SETTINGS_MEMBER = "Metadata/model_settings.config"
MAX_MEMBER_BYTES = 2 * 1024 * 1024 * 1024


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def write_json_atomic(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp_name, path)
    except BaseException:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _read_object_names(zf: zipfile.ZipFile) -> list[str]:
    if MODEL_SETTINGS_MEMBER not in zf.namelist():
        return []
    try:
        root = ET.fromstring(zf.read(MODEL_SETTINGS_MEMBER))
    except (ET.ParseError, KeyError):
        return []
    names: list[str] = []
    for element in root.iter():
        if _local_name(element.tag) != "metadata":
            continue
        if element.get("key") == "name" and element.get("value"):
            value = element.get("value", "")
            if value and value not in names:
                names.append(value)
    return names


def _read_plate_numbers(zf: zipfile.ZipFile) -> list[int]:
    if MODEL_SETTINGS_MEMBER not in zf.namelist():
        return []
    try:
        root = ET.fromstring(zf.read(MODEL_SETTINGS_MEMBER))
    except (ET.ParseError, KeyError):
        return []
    result: set[int] = set()
    for plate in root.iter():
        if _local_name(plate.tag) != "plate":
            continue
        for element in plate.iter():
            if _local_name(element.tag) != "metadata" or element.get("key") != "plater_id":
                continue
            try:
                result.add(int(element.get("value", "")))
            except ValueError:
                pass
    return sorted(result)


def _main_model_has_build_items(zf: zipfile.ZipFile) -> bool:
    try:
        root = ET.fromstring(zf.read("3D/3dmodel.model"))
    except (ET.ParseError, KeyError):
        return False
    for element in root.iter():
        if _local_name(element.tag) == "item":
            return True
    return False


def _read_version_metadata(
    zf: zipfile.ZipFile,
) -> tuple[str | None, str | None]:
    app_version = None
    client_version = None
    for member, key, target in (
        ("Metadata/creality.config", "AppVersion", "app"),
        ("Metadata/slice_info.config", "X-CX-Client-Version", "client"),
    ):
        if member not in zf.namelist():
            continue
        try:
            root = ET.fromstring(zf.read(member))
        except (ET.ParseError, KeyError):
            continue
        for element in root.iter():
            if _local_name(element.tag) not in {"metadata", "header_item"}:
                continue
            if element.get("key") != key or not element.get("value"):
                continue
            if target == "app":
                app_version = element.get("value")
            else:
                client_version = element.get("value")
            break
    return app_version, client_version


def inspect_project(path: str | Path) -> ProjectDocument:
    source = Path(path).expanduser().resolve()
    if not source.is_file():
        raise ValidationBlocked(
            "input_not_found",
            f"Input 3MF was not found: {source}",
        )
    if source.suffix.lower() != ".3mf":
        raise ValidationBlocked(
            "unsupported_input_format",
            "This project reader accepts Creality Print .3mf project files only.",
            details={"input": str(source), "suffix": source.suffix},
        )

    try:
        with zipfile.ZipFile(source, "r") as zf:
            infos = zf.infolist()
            members = [info.filename for info in infos]
            if PROJECT_SETTINGS_MEMBER not in members:
                raise ValidationBlocked(
                    "missing_project_settings",
                    "The 3MF does not contain Metadata/project_settings.config.",
                    details={"input": str(source)},
                )
            if any(info.file_size > MAX_MEMBER_BYTES for info in infos):
                raise ValidationBlocked(
                    "archive_member_too_large",
                    "A 3MF archive member exceeds the 2 GiB safety limit.",
                )
            settings = json.loads(zf.read(PROJECT_SETTINGS_MEMBER).decode("utf-8-sig"))
            if not isinstance(settings, dict):
                raise ValidationBlocked(
                    "invalid_project_settings",
                    "Metadata/project_settings.config must contain a JSON object.",
                )
            plate_numbers = sorted(
                {
                    int(match.group(1))
                    for member in members
                    if (match := re.fullmatch(r"Metadata/plate_(\d+)\.json", member))
                }
            )
            plate_numbers = sorted(set(plate_numbers) | set(_read_plate_numbers(zf)))
            if not plate_numbers and _main_model_has_build_items(zf):
                plate_numbers = [1]
            plate_info = None
            if len(plate_numbers) == 1 and "Metadata/plate_1.json" in members:
                try:
                    value = json.loads(zf.read("Metadata/plate_1.json").decode("utf-8-sig"))
                    plate_info = value if isinstance(value, dict) else None
                except (ValueError, json.JSONDecodeError):
                    plate_info = None
            object_names = _read_object_names(zf)
            app_version, client_version = _read_version_metadata(zf)
    except zipfile.BadZipFile as exc:
        raise ValidationBlocked(
            "invalid_3mf_archive",
            f"The input is not a valid ZIP-based 3MF project: {exc}",
        ) from exc
    except UnicodeDecodeError as exc:
        raise ValidationBlocked(
            "invalid_project_settings_encoding",
            "Metadata/project_settings.config is not valid UTF-8.",
        ) from exc
    except json.JSONDecodeError as exc:
        raise ValidationBlocked(
            "invalid_project_settings_json",
            f"Metadata/project_settings.config is not valid JSON: {exc}",
        ) from exc

    return ProjectDocument(
        path=source,
        sha256=sha256_file(source),
        settings=settings,
        members=members,
        plate_numbers=plate_numbers,
        plate_info=plate_info,
        object_names=object_names,
        app_version=app_version,
        client_version=client_version,
    )


def patch_project_settings(
    source: Path,
    output: Path,
    settings: dict[str, Any],
    *,
    overwrite: bool = False,
) -> None:
    """Copy a 3MF and atomically replace only its project settings JSON."""

    source = source.resolve()
    output = output.resolve()
    if output == source:
        raise ValidationBlocked(
            "source_overwrite_blocked",
            "The output path must differ from the source 3MF.",
        )
    if output.exists() and not overwrite:
        raise ValidationBlocked(
            "output_exists",
            f"Output already exists: {output}",
        )
    output.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=f".{output.stem}.", suffix=".3mf.tmp", dir=output.parent)
    os.close(fd)
    temp_path = Path(temp_name)
    try:
        with zipfile.ZipFile(source, "r") as zin, zipfile.ZipFile(
            temp_path,
            "w",
            compression=zipfile.ZIP_DEFLATED,
            compresslevel=6,
        ) as zout:
            for info in zin.infolist():
                data = zin.read(info.filename)
                if info.filename == PROJECT_SETTINGS_MEMBER:
                    data = json.dumps(
                        settings,
                        ensure_ascii=False,
                        indent=4,
                    ).encode("utf-8")
                zout.writestr(info, data)

        with zipfile.ZipFile(temp_path, "r") as check:
            check.testzip()
            written = json.loads(check.read(PROJECT_SETTINGS_MEMBER).decode("utf-8-sig"))
            if written != settings:
                raise ValidationBlocked(
                    "settings_roundtrip_mismatch",
                    "The rewritten 3MF did not round-trip project settings.",
                )
        os.replace(temp_path, output)
    except BaseException:
        try:
            temp_path.unlink()
        except OSError:
            pass
        raise

