"""Small, deterministic XLSX data workbooks for exported presentation charts."""

import io
import math
import zipfile
from xml.etree.ElementTree import Element, SubElement, tostring

SHEET_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
OFFICE_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
TYPE_NS = "http://schemas.openxmlformats.org/package/2006/content-types"
XLSX_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def column_name(index):
    result = ""
    while index:
        index, remainder = divmod(index - 1, 26)
        result = chr(65 + remainder) + result
    return result


def xml_bytes(root):
    return tostring(root, encoding="utf-8", xml_declaration=True)


def zip_part(archive, name, content):
    info = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
    info.compress_type = zipfile.ZIP_DEFLATED
    archive.writestr(info, content)


def relationships(target, kind):
    root = Element("Relationships", xmlns=REL_NS)
    SubElement(root, "Relationship", Id="rId1", Type=f"{OFFICE_REL}/{kind}", Target=target)
    return xml_bytes(root)


def worksheet(cells):
    root = Element("worksheet", xmlns=SHEET_NS)
    data = SubElement(root, "sheetData")
    rows = {}
    for (row, column), (text, numeric) in sorted(cells.items()):
        if row not in rows:
            rows[row] = SubElement(data, "row", r=str(row))
        cell = SubElement(rows[row], "c", r=f"{column_name(column)}{row}")
        if numeric:
            try:
                if not math.isfinite(float(text)):
                    continue
            except ValueError:
                continue
            SubElement(cell, "v").text = text
        else:
            cell.set("t", "inlineStr")
            text_node = SubElement(SubElement(cell, "is"), "t")
            text_node.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
            text_node.text = text
    return xml_bytes(root)


def build_workbook(cells):
    workbook = Element("workbook", xmlns=SHEET_NS, attrib={"xmlns:r": OFFICE_REL})
    sheets = SubElement(workbook, "sheets")
    SubElement(sheets, "sheet", name="Chart Data", sheetId="1", attrib={"r:id": "rId1"})
    types = Element("Types", xmlns=TYPE_NS)
    SubElement(
        types,
        "Default",
        Extension="rels",
        ContentType="application/vnd.openxmlformats-package.relationships+xml",
    )
    SubElement(types, "Default", Extension="xml", ContentType="application/xml")
    for part, kind in (("workbook", "sheet.main"), ("worksheets/sheet1", "worksheet")):
        SubElement(
            types,
            "Override",
            PartName=f"/xl/{part}.xml",
            ContentType=f"application/vnd.openxmlformats-officedocument.spreadsheetml.{kind}+xml",
        )
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as archive:
        for name, content in {
            "[Content_Types].xml": xml_bytes(types),
            "_rels/.rels": relationships("xl/workbook.xml", "officeDocument"),
            "xl/workbook.xml": xml_bytes(workbook),
            "xl/_rels/workbook.xml.rels": relationships("worksheets/sheet1.xml", "worksheet"),
            "xl/worksheets/sheet1.xml": worksheet(cells),
        }.items():
            zip_part(archive, name, content)
    return stream.getvalue()
