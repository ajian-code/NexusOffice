"""Source parts survive text edits; chart edits must never be silently reverted."""

import io
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from fastapi import HTTPException

from nexus.chart_preservation import (
    PRESENTATION_NS,
    ChartFidelityError,
    Package,
    preserve_charts,
)
from nexus.chart_workbook import OFFICE_REL, REL_NS, TYPE_NS
from tests.support import PPTX_DECLARATION, ServiceCase
from tests.test_chart_export import CHART_NS, chart_package


def packages():
    source = Package(chart_package())
    source.parts["ppt/slides/slide1.xml"] = (
        f'<p:sld xmlns:p="{PRESENTATION_NS}" xmlns:c="{CHART_NS}" xmlns:r="{OFFICE_REL}">'
        '<p:graphicFrame><p:nvGraphicFramePr><p:cNvPr name="Chart"/>'
        '</p:nvGraphicFramePr><c:chart r:id="chart"/></p:graphicFrame>'
        "<p:sp>original text</p:sp></p:sld>"
    ).encode()
    source.parts["ppt/slides/_rels/slide1.xml.rels"] = (
        f'<Relationships xmlns="{REL_NS}"><Relationship Id="chart" '
        f'Type="{OFFICE_REL}/chart" Target="../charts/chart1.xml"/></Relationships>'
    ).encode()
    source.parts["[Content_Types].xml"] = (
        f'<ct:Types xmlns:ct="{TYPE_NS}">{PPTX_DECLARATION}'
        '<ct:Default Extension="xml" ContentType="application/xml"/>'
        '<ct:Default Extension="xlsx" ContentType="application/vnd.openxmlformats-officedocument.'
        'spreadsheetml.sheet"/></ct:Types>'
    ).encode()
    baseline = source.bytes()
    source.parts["ppt/charts/chart1.xml"] = source.parts["ppt/charts/chart1.xml"].replace(
        b"<c:printSettings/>", b'<c:externalData r:id="workbook"/><c:printSettings/>'
    )
    source.parts["ppt/charts/_rels/chart1.xml.rels"] = source.parts[
        "ppt/charts/_rels/chart1.xml.rels"
    ].replace(
        b"</r:Relationships>",
        (
            f'<r:Relationship Id="workbook" Type="{OFFICE_REL}/package" '
            'Target="../embeddings/book.xlsx"/></r:Relationships>'
        ).encode(),
    )
    workbook = io.BytesIO()
    with ZipFile(workbook, "w") as archive:
        archive.writestr(
            "xl/worksheets/sheet1.xml", '<worksheet><c r="D2"><f>B2/C2</f></c></worksheet>'
        )
    source.parts["ppt/embeddings/book.xlsx"] = workbook.getvalue()
    edited = Package(baseline)
    edited.parts["ppt/slides/slide1.xml"] = edited.parts["ppt/slides/slide1.xml"].replace(
        b"original text", b"edited text"
    )
    return source.bytes(), baseline, edited.bytes()


class ChartPreservationTests(unittest.TestCase):
    def test_text_edit_keeps_source_chart_and_workbook_bytes(self):
        source, baseline, edited = packages()
        result = Package(preserve_charts(source, baseline, edited))
        original = Package(source)
        self.assertEqual(
            result.parts["ppt/charts/chart1.xml"], original.parts["ppt/charts/chart1.xml"]
        )
        self.assertIn(b"edited text", result.parts["ppt/slides/slide1.xml"])
        books = [v for k, v in result.parts.items() if k.endswith(".xlsx")]
        self.assertEqual(books, [original.parts["ppt/embeddings/book.xlsx"]])
        self.assertIn("ppt/charts/chart1.xml", result.closure("ppt/charts/chart1.xml"))
        _, overrides = result.content_types()
        self.assertTrue(any(k.endswith(".xlsx") for k in overrides))

    def test_engine_retained_workbook_is_not_duplicated(self):
        source, _, _ = packages()
        saved = Package(preserve_charts(source, source, source))
        book = "ppt/embeddings/book.xlsx"
        self.assertEqual([k for k in saved.parts if k.endswith(".xlsx")], [book])
        self.assertIn(book, saved.closure("ppt/charts/chart1.xml"))
        self.assertEqual(saved.parts[book], Package(source).parts[book])

    def test_changed_data_style_or_dependency_is_rejected(self):
        source, baseline, edited = packages()
        changes = [
            ("ppt/charts/chart1.xml", b">60<", b">99<"),
            ("ppt/charts/chart1.xml", b'<c:order val="0"', b'<c:order val="1"'),
            ("ppt/charts/style1.xml", b"untouched", b"different"),
        ]
        for part, old, new in changes:
            with self.subTest(part=part, change=old):
                changed = Package(edited)
                changed.parts[part] = changed.parts[part].replace(old, new)
                with self.assertRaises(ChartFidelityError):
                    preserve_charts(source, baseline, changed.bytes())

    def test_second_save_preserves_same_workbook_without_accumulation(self):
        source, baseline, edited = packages()
        first = preserve_charts(source, baseline, edited)
        second = preserve_charts(first, None, edited)
        self.assertEqual(first, second)
        for payload in (first, second):
            result = Package(payload)
            self.assertEqual(sum(n.endswith(".xlsx") for n in result.parts), 1)
            self.assertEqual(
                result.parts["ppt/charts/chart1.xml"],
                Package(source).parts["ppt/charts/chart1.xml"],
            )

    def test_missing_dependency_and_ambiguous_identity_fail_closed(self):
        source, baseline, edited = packages()
        broken = Package(source)
        del broken.parts["ppt/embeddings/book.xlsx"]
        with self.assertRaises(ChartFidelityError):
            preserve_charts(broken.bytes(), baseline, edited)
        broken = Package(baseline)
        broken.parts["ppt/slides/slide1.xml"] = b"<sld/>"
        with self.assertRaises(ChartFidelityError):
            preserve_charts(source, broken.bytes(), edited)

    def test_saved_signature_cannot_mask_changed_source_or_edited_chart(self):
        source, baseline, edited = packages()
        saved = Package(preserve_charts(source, baseline, edited))
        changed = Package(edited)
        changed.parts["ppt/charts/chart1.xml"] = changed.parts["ppt/charts/chart1.xml"].replace(
            b">60<", b">80<"
        )
        with self.assertRaises(ChartFidelityError):
            preserve_charts(saved.bytes(), None, changed.bytes())
        book = next(n for n in saved.parts if n.endswith(".xlsx"))
        saved.parts[book] += b"changed workbook"
        with self.assertRaises(ChartFidelityError):
            preserve_charts(saved.bytes(), None, edited)

    def test_native_workbook_edit_survives_and_next_save_keeps_changes(self):
        source, _, _ = packages()
        changed = Package(source)
        chart = "ppt/charts/chart1.xml"
        changed.parts[chart] = changed.parts[chart].replace(b">60<", b">99<")
        changed.parts["ppt/embeddings/book.xlsx"] += b"new formula and recalculated data"
        result = Package(preserve_charts(source, source, changed.bytes()))
        self.assertEqual(result.parts[chart], changed.parts[chart])
        self.assertEqual(
            result.parts["ppt/embeddings/book.xlsx"], changed.parts["ppt/embeddings/book.xlsx"]
        )
        again = Package(preserve_charts(result.bytes(), None, changed.bytes()))
        self.assertEqual(again.parts[chart], changed.parts[chart])

    def test_live_data_edit_after_autosave_uses_recorded_export(self):
        source, _, _ = packages()
        chart, book = "ppt/charts/chart1.xml", "ppt/embeddings/book.xlsx"
        live = Package(source)
        live.parts[chart] = live.parts[chart].replace(
            b"<c:printSettings/>", b'<c:style val="2"/><c:printSettings/>'
        )
        saved = preserve_charts(source, live.bytes(), live.bytes())
        for failure in (None, "cache-only", "style", "source-changed"):
            with self.subTest(failure=failure):
                edited = Package(live.bytes())
                edited.parts[chart] = edited.parts[chart].replace(b">60<", b">99<")
                if failure != "cache-only":
                    edited.parts[book] += b"recalculated workbook"
                if failure == "style":
                    edited.parts[chart] = edited.parts[chart].replace(b'val="2"', b'val="3"')
                previous = Package(saved)
                if failure == "source-changed":
                    previous.parts[chart] += b" "
                if failure:
                    with self.assertRaises(ChartFidelityError):
                        preserve_charts(previous.bytes(), None, edited.bytes())
                else:
                    result = Package(preserve_charts(saved, None, edited.bytes()))
                    self.assertEqual(result.parts[chart], edited.parts[chart])
                    self.assertEqual(result.parts[book], edited.parts[book])

    def test_native_data_edit_requires_unchanged_style_and_retained_source_workbook(self):
        source, _, _ = packages()
        chart, book = "ppt/charts/chart1.xml", "ppt/embeddings/book.xlsx"
        for failure in ("cache-only", "style", "reconstructed-book", "missing-book"):
            with self.subTest(failure=failure):
                baseline, edited = Package(source), Package(source)
                edited.parts[chart] = edited.parts[chart].replace(b">60<", b">99<")
                if failure != "cache-only":
                    edited.parts[book] += b"edited"
                if failure == "style":
                    edited.parts[chart] = edited.parts[chart].replace(
                        b'<c:order val="0"', b'<c:order val="1"'
                    )
                if failure == "reconstructed-book":
                    baseline.parts[book] += b"reconstructed"
                if failure == "missing-book":
                    del edited.parts[book]
                with self.assertRaises(ChartFidelityError):
                    preserve_charts(source, baseline.bytes(), edited.bytes())

    def test_layout_unit_rounding_is_tolerated_but_visible_moves_are_not(self):
        source, _, _ = packages()
        base = Package(source)
        chart = "ppt/charts/chart1.xml"
        base.parts[chart] = base.parts[chart].replace(
            b"<c:printSettings/>",
            b'<c:layout><c:manualLayout><c:x val="0.10001"/></c:manualLayout></c:layout>',
        )
        for value, accepted in ((b"0.10003", True), (b"0.15", False)):
            changed = Package(base.bytes())
            changed.parts[chart] = changed.parts[chart].replace(b"0.10001", value)
            if accepted:
                result = Package(preserve_charts(source, base.bytes(), changed.bytes()))
                self.assertEqual(result.parts[chart], Package(source).parts[chart])
            else:
                with self.assertRaises(ChartFidelityError):
                    preserve_charts(source, base.bytes(), changed.bytes())

    def test_random_axis_ids_normalize_but_axis_links_do_not(self):
        source, baseline, edited = packages()
        axes = b'<c:axId val="10"/><c:axId val="20"/><c:crossAx val="10"/>'
        base = Package(baseline)
        base.parts["ppt/charts/chart1.xml"] = base.parts["ppt/charts/chart1.xml"].replace(
            b"<c:printSettings/>", axes
        )
        changed = Package(edited)
        changed.parts["ppt/charts/chart1.xml"] = changed.parts["ppt/charts/chart1.xml"].replace(
            b"<c:printSettings/>",
            axes.replace(b'val="10"', b'val="777"').replace(b'val="20"', b'val="888"'),
        )
        result = Package(preserve_charts(source, base.bytes(), changed.bytes()))
        self.assertEqual(
            result.parts["ppt/charts/chart1.xml"], Package(source).parts["ppt/charts/chart1.xml"]
        )
        changed.parts["ppt/charts/chart1.xml"] = changed.parts["ppt/charts/chart1.xml"].replace(
            b'<c:crossAx val="777"', b'<c:crossAx val="888"'
        )
        with self.assertRaises(ChartFidelityError):
            preserve_charts(source, base.bytes(), changed.bytes())


class ChartSaveTests(ServiceCase):
    def test_wopi_preserves_formula_package_and_failure_keeps_last_good_version(self):
        source, baseline, edited = packages()
        file_id = self.upload(source)
        _, ticket = self.grant(file_id, download=True)
        wopi = self.wopi(self.browser(ticket), file_id)
        self.client.post(wopi, headers={"X-WOPI-Override": "LOCK", "X-WOPI-Lock": "fidelity"})
        path, query = wopi.split("?", 1)
        url = path + "/contents?" + query
        headers = {"X-WOPI-Override": "PUT", "X-WOPI-Lock": "fidelity"}
        with patch("nexus.services.fidelity.baseline_export", return_value=baseline):
            saved = self.client.post(url, content=edited, headers=headers)
            self.assertEqual(saved.status_code, 200, saved.text)
            good = self.client.get(url).content
            self.assertTrue(any(n.endswith(".xlsx") for n in Package(good).parts))
            changed = Package(edited)
            changed.parts["ppt/charts/chart1.xml"] = changed.parts["ppt/charts/chart1.xml"].replace(
                b">60<", b">123<"
            )
            rejected = self.client.post(url, content=changed.bytes(), headers=headers)
            self.assertEqual(rejected.status_code, 422, rejected.text)
            self.assertEqual(self.client.get(url).content, good)
            self.assertEqual(Package(self.runtime.recovery.read(file_id)).parts, changed.parts)
        with patch(
            "nexus.services.fidelity.baseline_export",
            side_effect=HTTPException(502, "CHART_FIDELITY_UNAVAILABLE"),
        ):
            failed = self.client.post(url, content=changed.bytes(), headers=headers)
            self.assertEqual(failed.status_code, 502)
            self.assertEqual(self.client.get(url).content, good)
