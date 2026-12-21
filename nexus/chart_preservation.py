"""Preserve unchanged charts and accept workbook-backed data edits without reverting them."""

import hashlib
import json
import posixpath

from nexus.chart_edits import data_edit_signature, is_native_data_edit, same_export, workbook_part
from nexus.chart_package import (
    PRESENTATION_NS as PRESENTATION_NS,
)
from nexus.chart_package import (
    ChartFidelityError as ChartFidelityError,
)
from nexus.chart_package import (
    Package as Package,
)
from nexus.chart_package import (
    chart_signature,
    relationships_path,
    resolve,
    source_digest,
)
from nexus.chart_workbook import REL_NS, TYPE_NS

PROVENANCE = "ppt/nexus-chart-fidelity.json"


def saved_records(source):
    valid = {}
    records = json.loads(source.parts.get(PROVENANCE, b"{}"))
    if not isinstance(records, dict):
        raise ChartFidelityError("Invalid preservation metadata")
    for chart in source.charts():
        record = records.get(chart, {})
        if not isinstance(record, dict):
            raise ChartFidelityError("Invalid chart metadata")
        if record.get("source") == source_digest(source, chart):
            if not isinstance(record.get("export"), str) or len(record["export"]) != 64:
                raise ChartFidelityError("Invalid chart signature")
            bytes.fromhex(record["export"])
            valid[chart] = record
    return valid


def saved_signatures(records):
    signatures = {}
    for chart, record in records.items():
        signatures.setdefault(bytes.fromhex(record["export"]), set()).add(chart)
    return signatures


def native_record(source, edited, original, chart, previous):
    """Remember the actual live export, whose defaults can differ after reopening."""
    try:
        old_book, new_book = workbook_part(source, original), workbook_part(edited, chart)
        signature = data_edit_signature(edited, chart, new_book).hex()
        retained = source.parts[old_book] == edited.parts[new_book]
        accepted = previous.get(original, {}).get("data_export") == signature
        return signature if retained or accepted else None
    except ChartFidelityError:
        return None


def copy_chart(source, target, original, destination):
    parts = sorted(source.closure(original), key=lambda p: hashlib.sha256(source.parts[p]).digest())
    digest = hashlib.sha256(b"".join(source.parts[p] for p in parts)).hexdigest()[:24]
    mapping = {
        p: f"ppt/preserved/{digest}-{i}{posixpath.splitext(p)[1]}" for i, p in enumerate(parts)
    }
    # CODE can already retain the original workbook at the same package path.
    for part in parts:
        if (
            part.endswith(".xlsx")
            and target.parts.get(part) == source.parts[part]
            and relationships_path(part) not in source.parts
            and relationships_path(part) not in target.parts
        ):
            mapping[part] = part
    mapping[original] = destination
    defaults, overrides = source.content_types()
    types = target.xml("[Content_Types].xml")
    for old, new in mapping.items():
        content_type = overrides.get(old) or defaults.get(posixpath.splitext(old)[1][1:])
        if not content_type:
            raise ChartFidelityError("Missing content type")
        target.parts[new] = source.parts[old]
        for existing in list(types.getElementsByTagNameNS(TYPE_NS, "Override")):
            if existing.getAttribute("PartName") == "/" + new:
                existing.parentNode.removeChild(existing)
        prefix = types.documentElement.prefix
        entry = types.createElementNS(TYPE_NS, f"{prefix}:Override" if prefix else "Override")
        entry.setAttribute("PartName", "/" + new)
        entry.setAttribute("ContentType", content_type)
        types.documentElement.appendChild(entry)
        old_rels, new_rels = relationships_path(old), relationships_path(new)
        target.parts.pop(new_rels, None)
        if old_rels in source.parts:
            relationships = source.xml(old_rels)
            for rel in relationships.getElementsByTagNameNS(REL_NS, "Relationship"):
                if rel.getAttribute("TargetMode") != "External":
                    dependency = mapping[resolve(old, rel.getAttribute("Target"))]
                    rel.setAttribute(
                        "Target", posixpath.relpath(dependency, posixpath.dirname(new))
                    )
            target.parts[new_rels] = relationships.toxml(encoding="UTF-8")
    target.parts["[Content_Types].xml"] = types.toxml(encoding="UTF-8")


def preserve_charts(source_payload, baseline_payload, edited_payload):
    source, edited = Package(source_payload), Package(edited_payload)
    previous = saved_records(source)
    signatures = saved_signatures(previous)
    before, current = source.frames(), edited.frames()
    identities = {}
    if before.keys() == current.keys() and len(set(current.values())) == len(current):
        identities = {current[key]: (before[key], None) for key in current}
    if baseline_payload is not None:
        baseline = Package(baseline_payload)
        converted = baseline.frames()
        if before.keys() != converted.keys() or set(before.values()) != source.charts():
            raise ChartFidelityError("Engine changed chart identity")
        for key, original in before.items():
            signature = chart_signature(baseline, converted[key])
            signatures.setdefault(signature, set()).add(original)
        current = edited.frames()
        if before.keys() == current.keys() and len(set(current.values())) == len(current):
            identities = {current[key]: (before[key], converted[key]) for key in current}
    replacements = []
    records = {}
    for chart in edited.charts():
        signature = chart_signature(edited, chart)
        matches = signatures.get(signature, set())
        if len(matches) != 1:
            identity = identities.get(chart)
            if matches or not identity:
                raise ChartFidelityError("Ambiguous chart edit")
            original, converted = identity
            known_data = native_record(source, edited, original, chart, previous)
            prior_data = previous.get(original, {}).get("data_export")
            changed_book = known_data and (
                source.parts[workbook_part(source, original)]
                != edited.parts[workbook_part(edited, chart)]
            )
            if changed_book and known_data == prior_data:
                pass
            elif converted and same_export(baseline, converted, edited, chart):
                replacements.append((original, chart))
            elif not converted or not is_native_data_edit(
                source, baseline, edited, original, converted, chart
            ):
                raise ChartFidelityError("Chart edit cannot retain workbook data and formatting")
        else:
            original = next(iter(matches))
            replacements.append((original, chart))
        records[chart] = {"export": signature.hex()}
        data_signature = native_record(source, edited, original, chart, previous)
        if data_signature or (original, chart) not in replacements:
            book = workbook_part(edited, chart)
            records[chart]["data_export"] = data_edit_signature(edited, chart, book).hex()
    for original, chart in replacements:
        copy_chart(source, edited, original, chart)
    for chart in records:
        records[chart]["source"] = source_digest(edited, chart)
    edited.parts[PROVENANCE] = json.dumps(records, sort_keys=True).encode()
    types = edited.xml("[Content_Types].xml")
    prefix = types.documentElement.prefix
    entry = types.createElementNS(TYPE_NS, f"{prefix}:Override" if prefix else "Override")
    entry.setAttribute("PartName", "/" + PROVENANCE)
    entry.setAttribute("ContentType", "application/json")
    if not any(
        n.getAttribute("PartName") == "/" + PROVENANCE
        for n in types.getElementsByTagNameNS(TYPE_NS, "Override")
    ):
        types.documentElement.appendChild(entry)
    edited.parts["[Content_Types].xml"] = types.toxml(encoding="UTF-8")
    return edited.bytes()
