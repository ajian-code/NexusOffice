"""Recover explicitly formatted date categories in orphaned CODE chart caches."""

import re
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation

CHART_NS = "http://schemas.openxmlformats.org/drawingml/2006/chart"
DATE_FORMAT = re.compile(r"(?:y{2}|y{4}|m{1,2}|d{1,2})(?:[/.-](?:y{2}|y{4}|m{1,2}|d{1,2})){2}")


def elements(node, name):
    return node.getElementsByTagNameNS(CHART_NS, name)


def children(node, name):
    return [
        child
        for child in node.childNodes
        if child.namespaceURI == CHART_NS and child.localName == name
    ]


def date_format(axis):
    formats = children(axis, "numFmt")
    if not formats:
        return None
    value = re.sub(r"\[\$-[0-9A-Fa-f]+\]", "", formats[0].getAttribute("formatCode"))
    value = value.lower()
    if DATE_FORMAT.fullmatch(value) and all(letter in value for letter in "ymd"):
        return value
    return None


def date_label(value, pattern, date1904):
    try:
        serial = Decimal(value)
        minimum = 0 if date1904 else 61
        if not serial.is_finite() or not minimum <= serial <= 2957000 or serial != int(serial):
            return None
        epoch = datetime(1904, 1, 1) if date1904 else datetime(1899, 12, 30)
        date = epoch + timedelta(days=int(serial))
    except (InvalidOperation, ValueError, OverflowError):
        return None
    parts = {
        "yyyy": str(date.year),
        "yy": f"{date.year % 100:02}",
        "m": str(date.month),
        "mm": f"{date.month:02}",
        "d": str(date.day),
        "dd": f"{date.day:02}",
    }
    return re.sub(r"yyyy|yy|mm|dd|m|d", lambda match: parts[match[0]], pattern)


def normalize_category(category, pattern, date1904):
    references = children(category, "strRef")
    if len(references) != 1:
        return
    caches = children(references[0], "strCache")
    if len(caches) != 1:
        return
    values = elements(caches[0], "v")
    labels = [
        date_label(
            "".join(n.data for n in value.childNodes if n.nodeType == n.TEXT_NODE),
            pattern,
            date1904,
        )
        for value in values
    ]
    # A mixed or already formatted category range must never be partly rewritten.
    if not values or any(label is None for label in labels):
        return
    for value, label in zip(values, labels, strict=True):
        for child in list(value.childNodes):
            value.removeChild(child)
        value.appendChild(value.ownerDocument.createTextNode(label))


def normalize_date_categories(root):
    """Apply only to explicit date axes and the series attached to those axes.

    Call only while reconstructing a missing workbook. Existing Excel workbooks,
    numeric categories and unsupported/custom date formats remain untouched.
    """
    axes = {}
    for axis in (*elements(root, "catAx"), *elements(root, "dateAx")):
        ids = children(axis, "axId")
        pattern = date_format(axis)
        if ids and pattern:
            axes[ids[0].getAttribute("val")] = pattern
    epochs = children(root, "date1904")
    date1904 = bool(epochs and epochs[0].getAttribute("val") in {"1", "true"})
    for area in elements(root, "plotArea"):
        for group in area.childNodes:
            if group.namespaceURI != CHART_NS or not group.localName.endswith("Chart"):
                continue
            patterns = {
                axes[n.getAttribute("val")]
                for n in children(group, "axId")
                if n.getAttribute("val") in axes
            }
            if len(patterns) != 1:
                continue
            for series in children(group, "ser"):
                for category in children(series, "cat"):
                    normalize_category(category, next(iter(patterns)), date1904)
