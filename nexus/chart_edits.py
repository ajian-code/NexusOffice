"""Accept data edits only when the engine retained the source workbook."""

import math

from nexus.chart_package import (
    CHART_NS,
    OFFICE_REL,
    ChartFidelityError,
    chart_signature,
    resolve,
)

CHART_2012_NS = "http://schemas.microsoft.com/office/drawing/2012/chart"


def workbook_part(package, chart):
    nodes = package.xml(chart).getElementsByTagNameNS(CHART_NS, "externalData")
    if len(nodes) != 1:
        raise ChartFidelityError("Missing embedded chart workbook")
    relationship_id = nodes[0].getAttributeNS(OFFICE_REL, "id")
    matches = [r for r in package.relationships(chart) if r.getAttribute("Id") == relationship_id]
    if len(matches) != 1:
        raise ChartFidelityError("Invalid chart workbook relationship")
    rel = matches[0]
    if rel.getAttribute("TargetMode") == "External" or not rel.getAttribute("Type").endswith(
        "/package"
    ):
        raise ChartFidelityError("Chart workbook must be embedded")
    part = resolve(chart, rel.getAttribute("Target"))
    if not part.endswith(".xlsx") or part not in package.parts:
        raise ChartFidelityError("Missing chart workbook part")
    return part


def data_edit_signature(package, chart, workbook):
    """Exclude calculated caches and workbook bytes, retaining all other properties."""
    root = package.xml(chart)
    for namespace, names in (
        (CHART_NS, ("numCache", "strCache")),
        (CHART_2012_NS, ("dlblRangeCache",)),
    ):
        for name in names:
            for node in root.getElementsByTagNameNS(namespace, name):
                while node.firstChild:
                    node.removeChild(node.firstChild)
    original_xml, original_book = package.parts[chart], package.parts[workbook]
    try:
        package.parts[chart] = root.toxml(encoding="UTF-8")
        package.parts[workbook] = b""
        return chart_signature(package, chart)
    finally:
        package.parts[chart], package.parts[workbook] = original_xml, original_book


def same_export(baseline, before, edited, after, *, data_only=False):
    """Ignore only subpixel layout rounding caused by EMU/model unit conversion."""
    root, reference = edited.xml(after), baseline.xml(before)
    layouts = root.getElementsByTagNameNS(CHART_NS, "manualLayout")
    originals = reference.getElementsByTagNameNS(CHART_NS, "manualLayout")
    if len(layouts) != len(originals):
        return False
    for layout, original in zip(layouts, originals, strict=True):
        for name in ("x", "y", "w", "h"):
            current = layout.getElementsByTagNameNS(CHART_NS, name)
            previous = original.getElementsByTagNameNS(CHART_NS, name)
            if len(current) != len(previous):
                return False
            for node, old in zip(current, previous, strict=True):
                value, expected = node.getAttribute("val"), old.getAttribute("val")
                if math.isclose(float(value), float(expected), rel_tol=0, abs_tol=0.0001):
                    node.setAttribute("val", expected)
    saved = edited.parts[after]
    try:
        edited.parts[after] = root.toxml(encoding="UTF-8")
        if data_only:
            return data_edit_signature(
                baseline, before, workbook_part(baseline, before)
            ) == data_edit_signature(edited, after, workbook_part(edited, after))
        return chart_signature(baseline, before) == chart_signature(edited, after)
    finally:
        edited.parts[after] = saved


def is_native_data_edit(source, baseline, edited, original, before, after):
    """An old cache-only engine, a structural edit or a style edit fails closed."""
    source_book = workbook_part(source, original)
    baseline_book = workbook_part(baseline, before)
    edited_book = workbook_part(edited, after)
    if source.parts[source_book] != baseline.parts[baseline_book]:
        return False
    if baseline.parts[baseline_book] == edited.parts[edited_book]:
        return False
    return same_export(baseline, before, edited, after, data_only=True)
