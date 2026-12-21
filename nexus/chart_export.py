"""Restore editable chart workbooks omitted by CODE's PPTX exporter.

Only orphaned cached chart references are repaired. Existing workbooks and
external links remain untouched. This reconstructs plotted values, not source
Excel formulas or unrelated worksheets.
"""

import io
import posixpath
import zipfile
from xml.dom import Node

from defusedxml.minidom import parseString

from nexus.chart_dates import normalize_date_categories
from nexus.chart_workbook import (
    OFFICE_REL,
    REL_NS,
    XLSX_TYPE,
    build_workbook,
    column_name,
    zip_part,
)

CHART_NS = "http://schemas.openxmlformats.org/drawingml/2006/chart"
MAX_CELLS = 100_000


def children(node, name=None):
    return [
        child
        for child in node.childNodes
        if child.nodeType == Node.ELEMENT_NODE
        and child.namespaceURI == CHART_NS
        and (name is None or child.localName == name)
    ]


def first(node, name):
    return next(iter(children(node, name)), None)


def text(node):
    return "".join(
        child.data
        for child in node.childNodes
        if child.nodeType in (Node.TEXT_NODE, Node.CDATA_SECTION_NODE)
    )


def cache_values(reference):
    cache = first(reference, "strCache") or first(reference, "numCache")
    if cache is None:
        return None
    count_node = first(cache, "ptCount")
    count = int(count_node.getAttribute("val")) if count_node else 0
    values = {}
    for point in children(cache, "pt"):
        index = int(point.getAttribute("idx"))
        value = first(point, "v")
        if index < 0 or index >= 1_048_575:
            raise ValueError("Invalid chart point index")
        if value is not None:
            values[index] = text(value)
        count = max(count, index + 1)
    if not 0 <= count <= 1_048_575 or len(values) > MAX_CELLS:
        raise ValueError("Chart data exceeds workbook limits")
    return values, count, cache.localName == "numCache"


def set_formula(reference, column, start, count):
    formula = first(reference, "f")
    if formula is None:
        prefix = reference.prefix
        formula = reference.ownerDocument.createElementNS(
            CHART_NS,
            f"{prefix}:f" if prefix else "f",
        )
        reference.insertBefore(formula, reference.firstChild)
    for child in list(formula.childNodes):
        formula.removeChild(child)
    address = f"'Chart Data'!${column_name(column)}${start}"
    if count > 1:
        address += f":${column_name(column)}${start + count - 1}"
    formula.appendChild(reference.ownerDocument.createTextNode(address))


def chart_cells(root):
    if any(
        root.getElementsByTagNameNS(CHART_NS, name)
        for name in ("numLit", "strLit", "multiLvlStrRef")
    ):
        return None
    cells = {}
    column = 0
    supported_references = 0
    for series in root.getElementsByTagNameNS(CHART_NS, "ser"):
        references = []
        fields = children(series)
        for errors in children(series, "errBars"):
            fields.extend(children(errors, "plus") + children(errors, "minus"))
        for field in fields:
            for reference in children(field):
                if reference.localName in {"numRef", "strRef"}:
                    values = cache_values(reference)
                    if values is None:
                        # A partially cached chart cannot safely be reconstructed.
                        return None
                    references.append((field.localName, reference, values))
                elif reference.localName == "multiLvlStrRef":
                    return None
        supported_references += len(references)
        title = next((data[0].get(0) for kind, _, data in references if kind == "tx"), None)
        if not title and first(series, "tx") is not None:
            value = first(first(series, "tx"), "v")
            title = text(value) if value is not None else None
        title = title or "Series"
        value_column = None
        for kind, reference, (values, count, numeric) in references:
            if kind == "tx":
                continue
            column += 1
            if column > 16_384:
                raise ValueError("Too many chart data columns")
            label = {
                "cat": "Category",
                "xVal": f"{title} · X",
                "bubbleSize": f"{title} · Size",
                "plus": f"{title} · Positive error",
                "minus": f"{title} · Negative error",
            }.get(kind, title)
            cells[1, column] = (label, False)
            if kind in {"val", "yVal"}:
                value_column = column
            for index, value in values.items():
                cells[index + 2, column] = (value, numeric)
            if len(cells) > MAX_CELLS:
                raise ValueError("Chart data exceeds workbook limits")
            set_formula(reference, column, 2, count)
        for kind, reference, _ in references:
            if kind == "tx":
                if value_column is None:
                    return None
                set_formula(reference, value_column, 1, 1)
    total_references = sum(
        len(root.getElementsByTagNameNS(CHART_NS, name)) for name in ("numRef", "strRef")
    )
    return cells if cells and supported_references == total_references else None


def add_external_data(root, relationship_id):
    prefix = root.prefix
    external = root.ownerDocument.createElementNS(
        CHART_NS,
        f"{prefix}:externalData" if prefix else "externalData",
    )
    external.setAttribute("xmlns:r", OFFICE_REL)
    external.setAttributeNS(OFFICE_REL, "r:id", relationship_id)
    following = next(
        (
            child
            for child in children(root)
            if child.localName in {"printSettings", "userShapes", "extLst"}
        ),
        None,
    )
    root.insertBefore(external, following)


def repair_chart(archive, name, root, index, additions):
    normalize_date_categories(root)
    cells = chart_cells(root)
    if cells is None:
        return False
    folder, filename = posixpath.split(name)
    rel_name = f"{folder}/_rels/{filename}.rels"
    rels = (
        parseString(archive.read(rel_name))
        if rel_name in archive.namelist()
        else parseString(f'<Relationships xmlns="{REL_NS}"/>')
    )
    ids = {
        node.getAttribute("Id")
        for node in rels.documentElement.childNodes
        if node.nodeType == Node.ELEMENT_NODE
    }
    relationship_id = "rIdNexusChartData"
    while relationship_id in ids:
        relationship_id += "_"
    workbook_name = f"ppt/embeddings/nexus-chart-data-{index}.xlsx"
    while workbook_name in archive.namelist() or workbook_name in additions:
        workbook_name = workbook_name.replace(".xlsx", "_.xlsx")
    prefix = rels.documentElement.prefix
    rel = rels.createElementNS(REL_NS, f"{prefix}:Relationship" if prefix else "Relationship")
    for key, value in {
        "Id": relationship_id,
        "Type": f"{OFFICE_REL}/package",
        "Target": posixpath.relpath(workbook_name, folder),
    }.items():
        rel.setAttribute(key, value)
    rels.documentElement.appendChild(rel)
    add_external_data(root, relationship_id)
    additions[name] = root.ownerDocument.toxml(encoding="utf-8")
    additions[rel_name] = rels.toxml(encoding="utf-8")
    additions[workbook_name] = build_workbook(cells)
    return workbook_name


def ensure_chart_workbooks(payload):
    additions = {}
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        types = None
        for index, name in enumerate(archive.namelist(), 1):
            if "/charts/" not in name or not name.endswith(".xml"):
                continue
            doc = parseString(archive.read(name))
            root = doc.documentElement
            if root.namespaceURI != CHART_NS or root.localName != "chartSpace":
                continue
            if first(root, "externalData") is not None:
                continue
            workbook_name = repair_chart(archive, name, root, index, additions)
            if not workbook_name:
                continue
            types = types or parseString(archive.read("[Content_Types].xml"))
            prefix = types.documentElement.prefix
            override = types.createElementNS(
                types.documentElement.namespaceURI,
                f"{prefix}:Override" if prefix else "Override",
            )
            override.setAttribute("PartName", "/" + workbook_name)
            override.setAttribute("ContentType", XLSX_TYPE)
            types.documentElement.appendChild(override)
        if not additions:
            return payload
        additions["[Content_Types].xml"] = types.toxml(encoding="utf-8")
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, "w") as output:
            for info in archive.infolist():
                output.writestr(info, additions.pop(info.filename, archive.read(info)))
            for name, content in additions.items():
                zip_part(output, name, content)
    return stream.getvalue()
