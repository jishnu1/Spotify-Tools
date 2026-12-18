from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import datetime
import io
import json
from pathlib import Path
import re
from typing import Sequence
from xml.sax.saxutils import escape as xml_escape
import zipfile

from spotify_tools.models import PlaylistBackup, TrackItem

SUPPORTED_FORMATS = ("csv", "xlsx", "md", "json")

FORMAT_ALIASES: dict[str, str] = {
    "csv": "csv",
    "xlsx": "xlsx",
    "excel": "xlsx",
    "md": "md",
    "markdown": "md",
    "json": "json",
}

EXTENSION_TO_FORMAT: dict[str, str] = {
    ".csv": "csv",
    ".xlsx": "xlsx",
    ".md": "md",
    ".markdown": "md",
    ".json": "json",
}

TRACK_HEADERS = [
    "Position",
    "Title",
    "Artists",
    "Album",
    "Added At",
    "Track ID",
    "URI",
    "Local",
]

_INVALID_FILENAME_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_INVALID_SHEET_NAME_RE = re.compile(r"[\\/?*\[\]:\x00-\x1f]")
_INVALID_XML_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")


@dataclass
class ExportResult:
    """Metadata describing a completed backup export."""

    format: str
    path: Path | None
    backup_count: int
    track_count: int


def normalize_format(fmt: str) -> str:
    """Normalize a format name or alias to a canonical format string."""
    key = fmt.strip().casefold()
    canonical = FORMAT_ALIASES.get(key)
    if not canonical:
        supported = ", ".join(SUPPORTED_FORMATS)
        raise ValueError(f"Unsupported export format '{fmt}'. Choose from: {supported}")
    return canonical


def resolve_export_format(fmt: str | None, output: str | Path | None = None) -> str:
    """Determine the canonical export format from explicit flag or output path extension."""
    if fmt:
        return normalize_format(fmt)
    if output is not None:
        out_str = str(output)
        if out_str != "-":
            ext = Path(out_str).suffix.casefold()
            if ext in EXTENSION_TO_FORMAT:
                return EXTENSION_TO_FORMAT[ext]
    return "csv"


def sanitize_filename(name: str, fallback: str = "playlist", max_length: int = 80) -> str:
    """Sanitize a playlist name or identifier for safe cross-platform filenames."""
    cleaned = _INVALID_FILENAME_RE.sub("_", name or "")
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .")
    if len(cleaned) > max_length:
        cleaned = cleaned[:max_length].rstrip(" .")
    return cleaned or fallback


def format_safe_stamp(iso_timestamp: str) -> str:
    """Convert an ISO timestamp to a filename-safe UTC stamp."""
    try:
        dt = datetime.fromisoformat(iso_timestamp.replace("Z", "+00:00"))
        return dt.strftime("%Y%m%dT%H%M%SZ")
    except ValueError:
        return sanitize_filename(iso_timestamp.replace(":", ""), fallback="backup")


def default_filename_for_backup(backup: PlaylistBackup, fmt: str) -> str:
    """Build a default filename like '<playlist_name>_<timestamp>.<ext>'."""
    canonical = normalize_format(fmt)
    base_name = sanitize_filename(backup.playlist.name, fallback=backup.playlist.id or "playlist")
    stamp = format_safe_stamp(backup.backed_up_at)
    return f"{base_name}_{stamp}.{canonical}"


def format_csv(backup: PlaylistBackup) -> str:
    """Render a PlaylistBackup's tracks as a UTF-8 CSV string."""
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(TRACK_HEADERS)
    for track in backup.tracks:
        writer.writerow(_track_csv_row(track))
    return buf.getvalue()


def format_markdown(backup: PlaylistBackup) -> str:
    """Render a PlaylistBackup as a Markdown document with metadata and track table."""
    pl = backup.playlist
    visibility = "Public" if pl.public else "Private"
    if pl.collaborative:
        visibility = f"{visibility} (Collaborative)"

    lines: list[str] = [
        f"# {_md_inline(pl.name or 'Untitled Playlist')}",
        "",
        f"- **Playlist ID:** `{pl.id}`",
        f"- **Visibility:** {visibility}",
    ]
    if pl.owner_id:
        lines.append(f"- **Owner:** `{pl.owner_id}`")
    if pl.description:
        lines.append(f"- **Description:** {_md_inline(pl.description)}")
    lines.extend(
        [
            f"- **Backup ID:** `{backup.backup_id}`",
            f"- **Backed Up At:** `{backup.backed_up_at}`",
            f"- **Tracks:** {len(backup.tracks)}",
            "",
        ]
    )

    if not backup.tracks:
        lines.append("*No tracks in this backup.*")
        lines.append("")
        return "\n".join(lines)

    headers = ["#", "Title", "Artists", "Album", "Added At", "URI", "Local"]
    lines.append("| " + " | ".join(headers) + " |")
    lines.append("| " + " | ".join(["---"] * len(headers)) + " |")

    for track in backup.tracks:
        cells = [
            str(track.position + 1),
            _md_cell(track.name),
            _md_cell(", ".join(track.artists)),
            _md_cell(track.album),
            _md_cell(track.added_at or ""),
            _md_cell(track.uri or ""),
            "Yes" if track.is_local else "No",
        ]
        lines.append("| " + " | ".join(cells) + " |")

    lines.append("")
    return "\n".join(lines)


def format_json(backup: PlaylistBackup) -> str:
    """Render a PlaylistBackup as pretty-printed JSON."""
    return json.dumps(backup.to_dict(), indent=2, ensure_ascii=False) + "\n"


def format_backups_json(backups: Sequence[PlaylistBackup]) -> str:
    """Render multiple PlaylistBackups as a pretty-printed JSON array."""
    return json.dumps([b.to_dict() for b in backups], indent=2, ensure_ascii=False) + "\n"


def render_backup_text(backup: PlaylistBackup, fmt: str) -> str:
    """Render a single backup as text for text-based formats (csv, md, json)."""
    canonical = normalize_format(fmt)
    if canonical == "csv":
        return format_csv(backup)
    if canonical == "md":
        return format_markdown(backup)
    if canonical == "json":
        return format_json(backup)
    raise ValueError(f"Format '{canonical}' is binary and cannot be rendered as plain text.")


def export_backup_to_file(
    backup: PlaylistBackup,
    output_path: Path,
    fmt: str | None = None,
) -> ExportResult:
    """Write a single PlaylistBackup to disk in the requested format."""
    canonical = resolve_export_format(fmt, output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    if canonical == "xlsx":
        write_xlsx_workbook([backup], output_path, include_summary=False)
    else:
        content = render_backup_text(backup, canonical)
        output_path.write_text(content, encoding="utf-8", newline="")

    return ExportResult(
        format=canonical,
        path=output_path,
        backup_count=1,
        track_count=len(backup.tracks),
    )


def export_backups_to_directory(
    backups: Sequence[PlaylistBackup],
    output_dir: Path,
    fmt: str,
) -> list[ExportResult]:
    """Export each backup as an individual file inside output_dir."""
    canonical = normalize_format(fmt)
    output_dir.mkdir(parents=True, exist_ok=True)

    used_names: set[str] = set()
    results: list[ExportResult] = []
    for backup in backups:
        filename = default_filename_for_backup(backup, canonical)
        if filename.casefold() in used_names:
            stem = Path(filename).stem
            filename = f"{stem}_{backup.backup_id[:8]}.{canonical}"
        used_names.add(filename.casefold())
        target = output_dir / filename
        results.append(export_backup_to_file(backup, target, fmt=canonical))
    return results


def export_backups_to_single_file(
    backups: Sequence[PlaylistBackup],
    output_path: Path,
    fmt: str | None = None,
) -> ExportResult:
    """Export multiple backups into a single multi-sheet XLSX or JSON array file."""
    canonical = resolve_export_format(fmt, output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    total_tracks = sum(len(b.tracks) for b in backups)

    if canonical == "xlsx":
        write_xlsx_workbook(backups, output_path, include_summary=len(backups) > 1)
    elif canonical == "json":
        output_path.write_text(format_backups_json(backups), encoding="utf-8")
    else:
        raise ValueError(
            f"Exporting multiple backups into a single '{canonical}' file is not supported. "
            "Pass a directory path for --output, or use xlsx/json format."
        )

    return ExportResult(
        format=canonical,
        path=output_path,
        backup_count=len(backups),
        track_count=total_tracks,
    )


def write_xlsx_workbook(
    backups: Sequence[PlaylistBackup],
    output_path: Path,
    include_summary: bool = True,
) -> None:
    """Write one or more backups to a valid OOXML .xlsx workbook using stdlib only."""
    sheets: list[tuple[str, list[list[object]], list[int]]] = []
    used_sheet_names: set[str] = set()

    if len(backups) == 1 and not include_summary:
        backup = backups[0]
        tracks_rows: list[list[object]] = [list(TRACK_HEADERS)]
        for track in backup.tracks:
            tracks_rows.append(_track_xlsx_row(track))
        sheets.append(("Tracks", tracks_rows, _estimate_col_widths(tracks_rows)))

        info_rows: list[list[object]] = [
            ["Field", "Value"],
            ["Playlist Name", backup.playlist.name],
            ["Playlist ID", backup.playlist.id],
            ["Visibility", "Public" if backup.playlist.public else "Private"],
            ["Collaborative", backup.playlist.collaborative],
            ["Owner ID", backup.playlist.owner_id],
            ["Snapshot ID", backup.playlist.snapshot_id],
            ["Description", backup.playlist.description],
            ["Backup ID", backup.backup_id],
            ["Backed Up At", backup.backed_up_at],
            ["Track Count", len(backup.tracks)],
            ["Skipped Local/Unavailable", backup.skipped_count()],
        ]
        sheets.append(("Backup Info", info_rows, _estimate_col_widths(info_rows)))
    else:
        summary_rows: list[list[object]] = [
            ["Playlist Name", "Playlist ID", "Backup ID", "Backed Up At", "Tracks", "Sheet"]
        ]
        track_sheets: list[tuple[str, list[list[object]], list[int]]] = []
        used_sheet_names.add("summary")

        for backup in backups:
            sheet_name = _unique_sheet_name(
                backup.playlist.name or backup.playlist.id,
                used_sheet_names,
            )
            summary_rows.append(
                [
                    backup.playlist.name,
                    backup.playlist.id,
                    backup.backup_id,
                    backup.backed_up_at,
                    len(backup.tracks),
                    sheet_name,
                ]
            )
            rows: list[list[object]] = [list(TRACK_HEADERS)]
            for track in backup.tracks:
                rows.append(_track_xlsx_row(track))
            track_sheets.append((sheet_name, rows, _estimate_col_widths(rows)))

        if include_summary:
            sheets.append(("Summary", summary_rows, _estimate_col_widths(summary_rows)))
        sheets.extend(track_sheets)

    _write_ooxml_package(sheets, output_path)


def _track_csv_row(track: TrackItem) -> list[object]:
    return [
        track.position + 1,
        track.name,
        ", ".join(track.artists),
        track.album,
        track.added_at or "",
        track.id or "",
        track.uri or "",
        "true" if track.is_local else "false",
    ]


def _track_xlsx_row(track: TrackItem) -> list[object]:
    return [
        track.position + 1,
        track.name,
        ", ".join(track.artists),
        track.album,
        track.added_at or "",
        track.id or "",
        track.uri or "",
        bool(track.is_local),
    ]


def _md_inline(text: str) -> str:
    return (text or "").replace("\r\n", " ").replace("\n", " ").strip()


def _md_cell(text: str) -> str:
    return _md_inline(text).replace("|", "\\|")


def _clean_xml_text(text: str) -> str:
    return _INVALID_XML_CHARS_RE.sub("", text)


def _col_letter(index: int) -> str:
    """Convert 0-based column index to Excel column letters (0 -> A, 26 -> AA)."""
    letters: list[str] = []
    n = index + 1
    while n > 0:
        n, rem = divmod(n - 1, 26)
        letters.append(chr(ord("A") + rem))
    return "".join(reversed(letters))


def _unique_sheet_name(raw_name: str, used_lower: set[str]) -> str:
    cleaned = _INVALID_SHEET_NAME_RE.sub("_", raw_name or "").strip(" '")
    if not cleaned:
        cleaned = "Playlist"
    base = cleaned[:31].rstrip(" '") or "Playlist"
    candidate = base
    suffix_idx = 2
    while candidate.casefold() in used_lower:
        suffix = f"_{suffix_idx}"
        candidate = f"{base[: 31 - len(suffix)]}{suffix}"
        suffix_idx += 1
    used_lower.add(candidate.casefold())
    return candidate


def _estimate_col_widths(rows: list[list[object]]) -> list[int]:
    if not rows:
        return []
    col_count = max(len(r) for r in rows)
    widths = [10] * col_count
    for row in rows:
        for idx, val in enumerate(row):
            length = len(str(val)) + 2
            if length > widths[idx]:
                widths[idx] = min(length, 60)
    return widths


def _build_worksheet_xml(rows: list[list[object]], col_widths: list[int]) -> str:
    parts = [
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">',
    ]
    if col_widths:
        parts.append("<cols>")
        for idx, width in enumerate(col_widths, 1):
            parts.append(f'<col min="{idx}" max="{idx}" width="{width}" customWidth="1"/>')
        parts.append("</cols>")

    parts.append("<sheetData>")
    for r_idx, row in enumerate(rows, 1):
        style_attr = ' s="1"' if r_idx == 1 else ""
        parts.append(f'<row r="{r_idx}">')
        for c_idx, val in enumerate(row):
            ref = f"{_col_letter(c_idx)}{r_idx}"
            if isinstance(val, bool):
                b_val = "1" if val else "0"
                parts.append(f'<c r="{ref}" t="b"{style_attr}><v>{b_val}</v></c>')
            elif isinstance(val, (int, float)):
                parts.append(f'<c r="{ref}" t="n"{style_attr}><v>{val}</v></c>')
            else:
                text = xml_escape(_clean_xml_text("" if val is None else str(val)))
                parts.append(
                    f'<c r="{ref}" t="inlineStr"{style_attr}><is><t xml:space="preserve">{text}</t></is></c>'
                )
        parts.append("</row>")
    parts.append("</sheetData>")
    parts.append("</worksheet>")
    return "".join(parts)


def _write_ooxml_package(
    sheets: list[tuple[str, list[list[object]], list[int]]],
    output_path: Path,
) -> None:
    content_type_overrides = [
        '<Override PartName="/xl/workbook.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>',
        '<Override PartName="/xl/styles.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>',
    ]
    workbook_sheets = []
    workbook_rels = [
        '<Relationship Id="rIdStyles" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" '
        'Target="styles.xml"/>'
    ]

    for idx, (sheet_name, _, _) in enumerate(sheets, 1):
        escaped_name = xml_escape(_clean_xml_text(sheet_name), {'"': "&quot;"})
        content_type_overrides.append(
            f'<Override PartName="/xl/worksheets/sheet{idx}.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        )
        workbook_sheets.append(
            f'<sheet name="{escaped_name}" sheetId="{idx}" r:id="rId{idx}"/>'
        )
        workbook_rels.append(
            f'<Relationship Id="rId{idx}" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
            f'Target="worksheets/sheet{idx}.xml"/>'
        )

    content_types_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        + "".join(content_type_overrides)
        + "</Types>"
    )

    root_rels_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="xl/workbook.xml"/>'
        "</Relationships>"
    )

    workbook_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        "<sheets>"
        + "".join(workbook_sheets)
        + "</sheets></workbook>"
    )

    workbook_rels_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        + "".join(workbook_rels)
        + "</Relationships>"
    )

    styles_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<fonts count="2">'
        '<font><sz val="11"/><name val="Calibri"/></font>'
        '<font><b/><sz val="11"/><name val="Calibri"/></font>'
        "</fonts>"
        '<fills count="2">'
        '<fill><patternFill patternType="none"/></fill>'
        '<fill><patternFill patternType="gray125"/></fill>'
        "</fills>"
        '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
        '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
        '<cellXfs count="2">'
        '<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
        '<xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1"/>'
        "</cellXfs>"
        "</styleSheet>"
    )

    with zipfile.ZipFile(output_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types_xml.encode("utf-8"))
        zf.writestr("_rels/.rels", root_rels_xml.encode("utf-8"))
        zf.writestr("xl/workbook.xml", workbook_xml.encode("utf-8"))
        zf.writestr("xl/_rels/workbook.xml.rels", workbook_rels_xml.encode("utf-8"))
        zf.writestr("xl/styles.xml", styles_xml.encode("utf-8"))
        for idx, (_, rows, col_widths) in enumerate(sheets, 1):
            sheet_xml = _build_worksheet_xml(rows, col_widths)
            zf.writestr(f"xl/worksheets/sheet{idx}.xml", sheet_xml.encode("utf-8"))
