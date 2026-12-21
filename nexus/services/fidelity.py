"""Accept native ONLYOFFICE chart workbooks and protect existing embedded formulas."""

import time
from contextlib import closing
from threading import BoundedSemaphore
from xml.parsers.expat import ExpatError
from zipfile import BadZipFile

import httpx
from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException
from fastapi import HTTPException

from nexus import nas_accounts
from nexus.chart_edits import workbook_part
from nexus.chart_export import ensure_chart_workbooks
from nexus.chart_preservation import ChartFidelityError, Package, preserve_charts
from nexus.office import validate_document
from nexus.services.catalog import file_content

_slots = BoundedSemaphore(1)


def baseline_export(runtime, source):
    if not _slots.acquire(blocking=False):
        raise HTTPException(503, "CHART_FIDELITY_BUSY")
    try:
        limit = runtime.preferences.limit()
        with httpx.Client(timeout=90, trust_env=False, follow_redirects=False) as client:
            with client.stream(
                "POST",
                f"{runtime.config.code_internal_url}/cool/convert-to/pptx",
                files={"data": ("baseline.pptx", source)},
            ) as response:
                response.raise_for_status()
                result = bytearray()
                for chunk in response.iter_bytes():
                    result.extend(chunk)
                    if len(result) > limit:
                        raise HTTPException(413, "FILE_TOO_LARGE")
        result = bytes(result)
        validate_document(result, "pptx", limit)
        return result
    except httpx.HTTPError:
        raise HTTPException(502, "CHART_FIDELITY_UNAVAILABLE") from None
    finally:
        _slots.release()


def formula_cells(book, limit):
    validate_document(book, "xlsx", limit)
    cells = set()
    for name, data in Package(book).parts.items():
        if name.startswith("xl/worksheets/sheet") and name.endswith(".xml"):
            for cell in ElementTree.fromstring(data).iterfind(".//{*}c"):
                if cell.find("{*}f") is not None:
                    cells.add((name, cell.get("r")))
    return cells


def moved_chart_key(before, after, key):
    # A slide reorder can renumber all package paths. Only pair an unambiguous
    # chart name, then require the same data and formulas before accepting it.
    matches = [old for old in before if old[1] == key[1]]
    if len(matches) == 1 and sum(new[1] == key[1] for new in after) == 1:
        return matches[0]


def chart_data(package, chart, book):
    series = ElementTree.fromstring(package.parts[chart]).iterfind(".//{*}f")
    data = [tuple(node.text for node in series)]
    for part, raw in sorted(Package(book).parts.items()):
        if part == "xl/sharedStrings.xml":
            data.append(tuple("".join(si.itertext()) for si in ElementTree.fromstring(raw)))
        elif part.startswith("xl/worksheets/sheet") and part.endswith(".xml"):
            cells = ElementTree.fromstring(raw).iterfind(".//{*}c")
            data.append(
                (
                    part,
                    [
                        (
                            c.get("r"),
                            c.get("t"),
                            c.findtext("{*}f"),
                            c.findtext("{*}v"),
                            c.findtext("{*}is/{*}t"),
                        )
                        for c in cells
                    ],
                )
            )
    return data


def native_workbooks(source, edited, limit):
    before, after = source.frames(), edited.frames()
    if not before or set(after.values()) != edited.charts():
        return False
    books, matched = set(), set()
    for key, chart in after.items():
        try:
            book = workbook_part(edited, chart)
            if book in books:
                return False
            books.add(book)
            current = edited.parts[book]
            retained = formula_cells(current, limit)
            old = key if key in before else moved_chart_key(before, after, key)
            if old is None:
                continue
            original = before[old]
            previous = source.parts[workbook_part(source, original)]
            existing = formula_cells(previous, limit)
        except ChartFidelityError:
            return False
        if not existing.issubset(retained):
            raise ChartFidelityError("Embedded formula removed")
        if key != old and chart_data(source, original, previous) != chart_data(
            edited, chart, current
        ):
            raise ChartFidelityError("Moved chart data changed")
        matched.add(old)
    return matched == before.keys()


def faithful_save(runtime, row, payload):
    try:
        edited = Package(payload)
        if not edited.charts():
            return payload
        source = file_content(runtime, row)
        validate_document(source, "pptx", runtime.preferences.limit())
        package = Package(source)
        if not package.charts():
            return ensure_chart_workbooks(payload)
        if set(package.frames().values()) != package.charts():
            raise ChartFidelityError("Missing source chart identity")
        if native_workbooks(package, edited, runtime.preferences.limit()):
            return payload
        try:
            return preserve_charts(source, None, payload)
        except ChartFidelityError:
            pass
        baseline = baseline_export(runtime, source)
        return preserve_charts(source, baseline, payload)
    except (ValueError, KeyError, BadZipFile, ExpatError, DefusedXmlException):
        error = HTTPException(422, "CHART_FIDELITY_CONFLICT")
    except HTTPException as caught:
        error = caught
    # Retain the attempted edit for recovery, but never replace the last good file.
    runtime.recovery.prepare(nas_accounts.recovery_id(row), row["current_hash"], payload)
    with closing(runtime.database()) as db, db:
        db.execute(
            "UPDATE files SET save_error=?, save_error_at=? WHERE id=?",
            (error.detail, time.time(), row["id"]),
        )
    raise error
