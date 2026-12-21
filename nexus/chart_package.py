"""Read chart package relationships and compare their OOXML content."""

import hashlib
import io
import posixpath
from zipfile import ZIP_DEFLATED, ZipFile

from defusedxml import minidom

from nexus.chart_export import CHART_NS
from nexus.chart_workbook import OFFICE_REL, REL_NS, TYPE_NS, zip_part

PRESENTATION_NS = "http://schemas.openxmlformats.org/presentationml/2006/main"


class ChartFidelityError(ValueError):
    """An edit cannot be merged without risking source chart data."""


def relationships_path(part):
    directory, name = posixpath.split(part)
    return f"{directory}/_rels/{name}.rels"


def resolve(part, target):
    if "\\" in target or ":" in target or "?" in target or "#" in target:
        raise ChartFidelityError("Unsupported package relationship")
    result = posixpath.normpath(posixpath.join(posixpath.dirname(part), target))
    if result.startswith("/"):
        result = result[1:]
    if result == ".." or result.startswith("../"):
        raise ChartFidelityError("Invalid package relationship")
    return result


class Package:
    def __init__(self, payload):
        with ZipFile(io.BytesIO(payload)) as archive:
            if len(archive.namelist()) != len(set(archive.namelist())):
                raise ChartFidelityError("Duplicate package parts")
            self.parts = {name: archive.read(name) for name in archive.namelist()}

    def xml(self, part):
        return minidom.parseString(self.parts[part])

    def relationships(self, part):
        name = relationships_path(part)
        if name not in self.parts:
            return []
        return list(self.xml(name).getElementsByTagNameNS(REL_NS, "Relationship"))

    def charts(self):
        return {
            name
            for name in self.parts
            if name.endswith(".xml")
            and "/charts/" in name
            and self.xml(name).documentElement.namespaceURI == CHART_NS
            and self.xml(name).documentElement.localName == "chartSpace"
        }

    def frames(self):
        result = {}
        for slide in self.parts:
            if not slide.startswith("ppt/slides/slide") or not slide.endswith(".xml"):
                continue
            rels = {r.getAttribute("Id"): r for r in self.relationships(slide)}
            for frame in self.xml(slide).getElementsByTagNameNS(PRESENTATION_NS, "graphicFrame"):
                charts = frame.getElementsByTagNameNS(CHART_NS, "chart")
                names = frame.getElementsByTagNameNS(PRESENTATION_NS, "cNvPr")
                if len(charts) != 1 or len(names) != 1:
                    continue
                key = (slide, names[0].getAttribute("name"))
                if key in result:
                    raise ChartFidelityError("Ambiguous chart identity")
                rel = rels[charts[0].getAttributeNS(OFFICE_REL, "id")]
                result[key] = resolve(slide, rel.getAttribute("Target"))
        return result

    def closure(self, root):
        pending, found = [root], set()
        while pending:
            part = pending.pop()
            if part in found:
                continue
            if part not in self.parts:
                raise ChartFidelityError("Missing chart dependency")
            found.add(part)
            for rel in self.relationships(part):
                if rel.getAttribute("TargetMode") != "External":
                    pending.append(resolve(part, rel.getAttribute("Target")))
        return found

    def content_types(self):
        root = self.xml("[Content_Types].xml")
        defaults = {
            n.getAttribute("Extension"): n.getAttribute("ContentType")
            for n in root.getElementsByTagNameNS(TYPE_NS, "Default")
        }
        overrides = {
            n.getAttribute("PartName").lstrip("/"): n.getAttribute("ContentType")
            for n in root.getElementsByTagNameNS(TYPE_NS, "Override")
        }
        return defaults, overrides

    def bytes(self):
        output = io.BytesIO()
        with ZipFile(output, "w", ZIP_DEFLATED) as archive:
            for name, content in self.parts.items():
                zip_part(archive, name, content)
        return output.getvalue()


def chart_signature(package, chart):
    """Compare every chart property; normalize only generated axis identities."""
    root = package.xml(chart)
    axis_ids = {}
    for node in root.getElementsByTagNameNS(CHART_NS, "*"):
        if node.localName in {"axId", "crossAx"}:
            value = node.getAttribute("val")
            node.setAttribute("val", str(axis_ids.setdefault(value, len(axis_ids))))
    dependencies = []
    for part in sorted(package.closure(chart) - {chart}):
        dependencies.append((part, package.parts[part]))
    # Relationships are also compared: equal cached values alone are not proof.
    relations = package.parts.get(relationships_path(chart), b"")
    return hashlib.sha256(repr((xml_value(root), relations, dependencies)).encode()).digest()


def source_digest(package, chart):
    digest = hashlib.sha256()
    for part in sorted(package.closure(chart)):
        for name in (part, relationships_path(part)):
            digest.update(name.encode())
            digest.update(hashlib.sha256(package.parts.get(name, b"")).digest())
    return digest.hexdigest()


def xml_value(node):
    if node.nodeType in {node.TEXT_NODE, node.CDATA_SECTION_NODE}:
        return node.data
    if node.nodeType not in {node.DOCUMENT_NODE, node.ELEMENT_NODE}:
        return None
    attributes = []
    if node.attributes:
        for attr in node.attributes.values():
            if attr.namespaceURI != "http://www.w3.org/2000/xmlns/":
                attributes.append((attr.namespaceURI or "", attr.localName, attr.value))
    return (
        node.namespaceURI,
        node.localName,
        tuple(sorted(attributes)),
        tuple(xml_value(child) for child in node.childNodes),
    )
