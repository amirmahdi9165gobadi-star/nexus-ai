"""Filesystem tools constrained to canonical paths beneath explicitly allowed roots."""

from __future__ import annotations

import asyncio
import logging
import os
import tempfile
import zipfile
from pathlib import Path
from collections.abc import Sequence
from typing import Any

from nexus.tools.base import BaseTool, ToolResult

logger = logging.getLogger("nexus.tools.files")
MAX_LIST_RESULTS = 2_000
MAX_ZIP_FILES = 5_000
MAX_ZIP_BYTES = 1_000_000_000


class FileAccessError(ValueError):
    """Path is outside the user's configured file whitelist or unsafe to use."""


class SandboxedFileTool(BaseTool):
    requires_confirmation = True

    def __init__(self, allowed_directories: Sequence[str | Path] | None = None) -> None:
        defaults = [Path.home() / "Downloads", Path.home() / "Desktop"]
        self.allowed_directories = [
            Path(item).expanduser() for item in (allowed_directories or defaults)
        ]

    def _roots(self) -> list[Path]:
        roots: list[Path] = []
        for configured in self.allowed_directories:
            try:
                root = configured.expanduser().resolve(strict=True)
            except (OSError, RuntimeError):
                continue
            if root.is_dir() and root not in roots:
                roots.append(root)
        return roots

    @staticmethod
    def _reject_traversal(value: str) -> None:
        normalized = value.replace("\\", "/")
        if "\x00" in value or any(part == ".." for part in normalized.split("/")):
            raise FileAccessError("Parent-directory traversal is not permitted.")

    def _resolve_path(
        self,
        value: str,
        *,
        must_exist: bool,
        require_directory: bool = False,
    ) -> tuple[Path, Path]:
        if not isinstance(value, str):
            raise FileAccessError("Path must be text.")
        raw = value.strip()
        self._reject_traversal(raw)
        roots = self._roots()
        if not roots:
            raise FileAccessError("No configured allowed directory is currently available.")
        supplied = Path(raw).expanduser() if raw else roots[0]
        candidates = [supplied] if supplied.is_absolute() else [root / supplied for root in roots]
        for candidate in candidates:
            try:
                canonical = candidate.resolve(strict=must_exist)
            except (OSError, RuntimeError):
                continue
            for root in roots:
                try:
                    canonical.relative_to(root)
                except ValueError:
                    continue
                if must_exist and not canonical.exists():
                    continue
                if require_directory and (not canonical.is_dir() or canonical.is_symlink()):
                    continue
                if must_exist and candidate.is_symlink():
                    # Even an in-root symlink is unnecessary authority for filesystem actions.
                    raise FileAccessError("Symbolic links are not followed by file tools.")
                return root, canonical
        raise FileAccessError("Path is outside the configured allowed directories or unavailable.")

    def _iter_files(self, root: Path, folder: Path, recursive: bool) -> list[Path]:
        paths: list[Path] = []
        if not recursive:
            for candidate in folder.iterdir():
                if candidate.is_file() and not candidate.is_symlink():
                    try:
                        resolved = candidate.resolve(strict=True)
                        resolved.relative_to(root)
                        paths.append(resolved)
                    except (OSError, RuntimeError, ValueError):
                        continue
            return paths
        for current, directories, filenames in os.walk(folder, followlinks=False):
            current_path = Path(current)
            safe_directories: list[str] = []
            for directory in directories:
                path = current_path / directory
                if path.is_symlink():
                    continue
                try:
                    path.resolve(strict=True).relative_to(root)
                except (OSError, RuntimeError, ValueError):
                    continue
                safe_directories.append(directory)
            directories[:] = safe_directories
            for filename in filenames:
                candidate = current_path / filename
                if candidate.is_symlink():
                    continue
                try:
                    resolved = candidate.resolve(strict=True)
                    resolved.relative_to(root)
                    if resolved.is_file():
                        paths.append(resolved)
                except (OSError, RuntimeError, ValueError):
                    continue
                if len(paths) >= MAX_LIST_RESULTS:
                    return paths
        return paths


class ListFilesTool(SandboxedFileTool):
    name = "list_files"
    description = "List filenames inside an allowed Downloads/Desktop or configured folder."
    parameters_schema = {
        "type": "object",
        "properties": {
            "directory": {"type": "string", "maxLength": 2048},
            "recursive": {"type": "boolean"},
            "limit": {"type": "integer", "minimum": 1, "maximum": MAX_LIST_RESULTS},
        },
    }

    async def execute(
        self, directory: str = "", recursive: bool = False, limit: int = 100, **kwargs: Any
    ) -> ToolResult:
        try:
            root, folder = await asyncio.to_thread(
                self._resolve_path, directory, must_exist=True, require_directory=True
            )
            files = await asyncio.to_thread(self._iter_files, root, folder, recursive)
            rows = [
                str(path.relative_to(root))
                for path in files[: max(1, min(limit, MAX_LIST_RESULTS))]
            ]
            return ToolResult(
                success=True,
                output="\n".join(rows) if rows else "No files found in the allowed folder.",
                data={"files": rows, "count": len(rows)},
            )
        except (OSError, ValueError) as exc:
            return ToolResult(success=False, output=str(exc))


class SearchFilesTool(SandboxedFileTool):
    name = "search_files"
    description = "Search allowed folders for filenames containing a case-insensitive phrase."
    parameters_schema = {
        "type": "object",
        "properties": {
            "query": {"type": "string", "minLength": 1, "maxLength": 256},
            "directory": {"type": "string", "maxLength": 2048},
            "limit": {"type": "integer", "minimum": 1, "maximum": 200},
        },
        "required": ["query"],
    }

    async def execute(
        self, query: str, directory: str = "", limit: int = 50, **kwargs: Any
    ) -> ToolResult:
        needle = query.strip().casefold()
        if not needle:
            return ToolResult(success=False, output="Search phrase cannot be blank.")
        try:
            root, folder = await asyncio.to_thread(
                self._resolve_path, directory, must_exist=True, require_directory=True
            )
            files = await asyncio.to_thread(self._iter_files, root, folder, True)
            found = [path for path in files if needle in path.name.casefold()][
                : max(1, min(limit, 200))
            ]
            rows = [str(path.relative_to(root)) for path in found]
            return ToolResult(
                success=True,
                output="\n".join(rows) if rows else "No matching filenames found.",
                data={"files": rows, "count": len(rows)},
            )
        except (OSError, ValueError) as exc:
            return ToolResult(success=False, output=str(exc))


class OrganizeFolderByExtensionTool(SandboxedFileTool):
    name = "organize_folder_by_extension"
    description = "Move direct files into extension-named subfolders within an allowed folder."
    parameters_schema = {
        "type": "object",
        "properties": {"directory": {"type": "string", "maxLength": 2048}},
        "required": ["directory"],
    }

    async def execute(self, directory: str, **kwargs: Any) -> ToolResult:
        try:
            root, folder = await asyncio.to_thread(
                self._resolve_path, directory, must_exist=True, require_directory=True
            )
            moved = await asyncio.to_thread(self._organize, root, folder)
            return ToolResult(
                success=True,
                output=f"Organized {len(moved)} file(s) into extension folders.",
                data={"moved": moved},
            )
        except (OSError, ValueError) as exc:
            return ToolResult(success=False, output=str(exc))

    @staticmethod
    def _organize(root: Path, folder: Path) -> list[str]:
        moved: list[str] = []
        for source in folder.iterdir():
            if not source.is_file() or source.is_symlink():
                continue
            try:
                source.resolve(strict=True).relative_to(root)
            except (OSError, RuntimeError, ValueError):
                continue
            suffix = source.suffix.lower().lstrip(".") or "no_extension"
            requested_destination_dir = folder / suffix
            if requested_destination_dir.is_symlink():
                continue
            destination_dir = requested_destination_dir.resolve(strict=False)
            destination_dir.relative_to(root)
            destination_dir.mkdir(exist_ok=True)
            destination = destination_dir / source.name
            if destination.exists() or destination.is_symlink():
                continue
            source.replace(destination)
            moved.append(str(destination.relative_to(root)))
        return moved


class CreateZipTool(SandboxedFileTool):
    name = "create_zip"
    description = "Create a ZIP archive of an allowed folder without following symlinks."
    parameters_schema = {
        "type": "object",
        "properties": {
            "directory": {"type": "string", "maxLength": 2048},
            "archive_name": {"type": "string", "maxLength": 160},
        },
        "required": ["directory"],
    }

    async def execute(self, directory: str, archive_name: str = "", **kwargs: Any) -> ToolResult:
        try:
            root, folder = await asyncio.to_thread(
                self._resolve_path, directory, must_exist=True, require_directory=True
            )
            archive = await asyncio.to_thread(self._create_zip, root, folder, archive_name)
            return ToolResult(
                success=True,
                output=f"Created ZIP archive: {archive.relative_to(root)}",
                data={"archive": str(archive.relative_to(root))},
            )
        except (OSError, ValueError, zipfile.BadZipFile) as exc:
            return ToolResult(success=False, output=str(exc))

    def _create_zip(self, root: Path, folder: Path, archive_name: str) -> Path:
        name = archive_name.strip() or f"{folder.name or 'archive'}.zip"
        self._reject_traversal(name)
        if Path(name).name != name or "/" in name or "\\" in name:
            raise FileAccessError("Archive name must be a filename, not a path.")
        if not name.casefold().endswith(".zip"):
            name += ".zip"
        requested_target = folder / name
        if requested_target.exists() or requested_target.is_symlink():
            raise FileAccessError("Archive target already exists; choose a different name.")
        target = requested_target.resolve(strict=False)
        target.relative_to(root)
        if target.is_symlink():
            raise FileAccessError("Archive target cannot be a symbolic link.")
        files = self._iter_files(root, folder, True)
        files = [path for path in files if path != target]
        if len(files) > MAX_ZIP_FILES:
            raise FileAccessError("Folder contains too many files to archive safely.")
        if sum(path.stat().st_size for path in files) > MAX_ZIP_BYTES:
            raise FileAccessError("Folder exceeds the safe ZIP size limit.")
        fd, temp_name = tempfile.mkstemp(prefix=".nexus-", suffix=".zip.tmp", dir=folder)
        os.close(fd)
        temp_path = Path(temp_name)
        try:
            with zipfile.ZipFile(temp_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                for path in files:
                    try:
                        path.resolve(strict=True).relative_to(root)
                    except (OSError, RuntimeError, ValueError):
                        continue
                    archive.write(path, path.relative_to(folder))
            temp_path.replace(target)
        finally:
            temp_path.unlink(missing_ok=True)
        return target
