"""Regression tests for PowerPoint-editable chart data after CODE saves."""

import io
import posixpath
import unittest
import zipfile
from xml.etree import ElementTree as ET

from nexus.chart_export import CHART_NS, ensure_chart_workbooks
from nexus.chart_workbook import OFFICE_REL, REL_NS, SHEET_NS, TYPE_NS, column_name, zip_part
from tests.support import PPTX_DECLARATION, PPTX_RELS, ServiceCase

NS = {"c": CHART_NS, "r": REL_NS, "s": SHEET_NS, "ct": TYPE_NS}


def chart_package(kind="barChart", *, external=False, sparse=False):
    chart = f"""<c:chartSpace xmlns:c="{CHART_NS}" xmlns:r="{OFFICE_REL}"
        xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006"
        xmlns:custom="urn:test:extension" mc:Ignorable="custom">
      <c:chart><c:plotArea><c:{kind}><c:ser>
       <c:idx val="0"/><c:order val="0"/>
       <c:tx><c:strRef><c:f>label 0</c:f><c:strCache><c:ptCount val="1"/>
        <c:pt idx="0"><c:v>Revenue &amp; costs</c:v></c:pt></c:strCache></c:strRef></c:tx>
       <c:cat><c:strRef><c:f>categories</c:f><c:strCache><c:ptCount val="3"/>
        <c:pt idx="0"><c:v>一月</c:v></c:pt><c:pt idx="1"><c:v>=literal</c:v></c:pt>
        <c:pt idx="2"><c:v>Mar</c:v></c:pt></c:strCache></c:strRef></c:cat>
       <c:val><c:numRef><c:f>0</c:f><c:numCache><c:formatCode>General</c:formatCode>
        <c:ptCount val="3"/><c:pt idx="0"><c:v>60</c:v></c:pt>
        {"" if sparse else '<c:pt idx="1"><c:v>-2.5</c:v></c:pt>'}
        <c:pt idx="2"><c:v>0</c:v></c:pt></c:numCache></c:numRef></c:val>
       </c:ser></c:{kind}></c:plotArea></c:chart>
       {'<c:externalData r:id="existing"/>' if external else ""}
       <c:printSettings/><c:extLst><custom:keep/></c:extLst></c:chartSpace>"""
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        zip_part(
            archive,
            "[Content_Types].xml",
            f'<ct:Types xmlns:ct="{TYPE_NS}">{PPTX_DECLARATION}</ct:Types>',
        )
        zip_part(archive, "_rels/.rels", PPTX_RELS)
        zip_part(archive, "ppt/presentation.xml", "<presentation/>")
        zip_part(archive, "ppt/charts/chart1.xml", chart)
        zip_part(
            archive,
            "ppt/charts/_rels/chart1.xml.rels",
            f'<r:Relationships xmlns:r="{REL_NS}"><r:Relationship '
            'Id="style" Type="urn:style" Target="style1.xml"/></r:Relationships>',
        )
        zip_part(archive, "ppt/charts/style1.xml", "<style>untouched</style>")
        if external:
            zip_part(archive, "ppt/embeddings/source.xlsx", b"preserve original bytes")
    return output.getvalue()


def replace_chart(payload, old, new):
    output = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(payload)) as archive, zipfile.ZipFile(output, "w") as dest:
        for item in archive.infolist():
            content = archive.read(item)
            if item.filename == "ppt/charts/chart1.xml":
                content = content.replace(old, new)
            zip_part(dest, item.filename, content)
    return output.getvalue()


class ChartExportTests(unittest.TestCase):
    def inspect(self, payload):
        archive = zipfile.ZipFile(io.BytesIO(payload))
        root = ET.fromstring(archive.read("ppt/charts/chart1.xml"))
        rels = ET.fromstring(archive.read("ppt/charts/_rels/chart1.xml.rels"))
        external = root.find("c:externalData", NS)
        rel_id = external.get(f"{{{OFFICE_REL}}}id")
        rel = next(node for node in rels if node.get("Id") == rel_id)
        self.assertEqual(rel.get("Type"), f"{OFFICE_REL}/package")
        name = posixpath.normpath(posixpath.join("ppt/charts", rel.get("Target")))
        workbook = zipfile.ZipFile(io.BytesIO(archive.read(name)))
        sheet = ET.fromstring(workbook.read("xl/worksheets/sheet1.xml"))
        cells = {cell.get("r"): cell for cell in sheet.findall(".//s:c", NS)}
        return archive, root, workbook, cells

    def test_common_charts_have_consistent_workbook_values_and_formula_relationships(self):
        for kind in (
            "barChart",
            "lineChart",
            "pieChart",
            "doughnutChart",
            "areaChart",
            "radarChart",
        ):
            with self.subTest(kind=kind):
                result = ensure_chart_workbooks(chart_package(kind))
                archive, root, workbook, cells = self.inspect(result)
                self.assertEqual(cells["A1"].find("s:is/s:t", NS).text, "Category")
                self.assertEqual(cells["B1"].find("s:is/s:t", NS).text, "Revenue & costs")
                self.assertEqual(cells["A2"].find("s:is/s:t", NS).text, "一月")
                self.assertEqual(cells["A3"].find("s:is/s:t", NS).text, "=literal")
                self.assertEqual(cells["A3"].get("t"), "inlineStr")
                self.assertEqual(cells["B2"].find("s:v", NS).text, "60")
                self.assertEqual(cells["B3"].find("s:v", NS).text, "-2.5")
                self.assertEqual(cells["B4"].find("s:v", NS).text, "0")
                self.assertEqual(
                    [f.text for f in root.findall(".//c:f", NS)],
                    ["'Chart Data'!$B$1", "'Chart Data'!$A$2:$A$4", "'Chart Data'!$B$2:$B$4"],
                )
                self.assertIsNone(workbook.testzip())
                self.assertIsNone(archive.testzip())
                self.assertEqual(ensure_chart_workbooks(result), result)

    def test_scatter_and_bubble_use_separate_x_y_and_size_ranges(self):
        source = chart_package("scatterChart")
        with zipfile.ZipFile(io.BytesIO(source)) as archive:
            xml = archive.read("ppt/charts/chart1.xml")
        category = xml[xml.index(b"<c:cat>") : xml.index(b"</c:cat>") + len(b"</c:cat>")]
        source = replace_chart(
            source,
            category,
            b'<c:xVal><c:numRef><c:f>x</c:f><c:numCache><c:ptCount val="3"/>'
            b'<c:pt idx="0"><c:v>1</c:v></c:pt><c:pt idx="1"><c:v>2</c:v></c:pt>'
            b'<c:pt idx="2"><c:v>3</c:v></c:pt></c:numCache></c:numRef></c:xVal>',
        )
        source = replace_chart(source, b"c:val", b"c:yVal")
        _, root, _, cells = self.inspect(ensure_chart_workbooks(source))
        self.assertEqual(cells["A1"].find("s:is/s:t", NS).text, "Revenue & costs · X")
        self.assertEqual(root.find(".//c:yVal/c:numRef/c:f", NS).text, "'Chart Data'!$B$2:$B$4")
        size = (
            b'<c:bubbleSize><c:numRef><c:f>size</c:f><c:numCache><c:ptCount val="3"/>'
            b'<c:pt idx="0"><c:v>4</c:v></c:pt></c:numCache></c:numRef></c:bubbleSize>'
        )
        source = replace_chart(source, b"scatterChart", b"bubbleChart")
        source = replace_chart(source, b"</c:ser>", size + b"</c:ser>")
        _, root, _, cells = self.inspect(ensure_chart_workbooks(source))
        self.assertEqual(cells["C2"].find("s:v", NS).text, "4")
        self.assertEqual(
            root.find(".//c:bubbleSize/c:numRef/c:f", NS).text, "'Chart Data'!$C$2:$C$4"
        )

    def test_incomplete_or_unsupported_data_is_not_partially_rewritten(self):
        source = chart_package()
        for old, new in (
            (b"strCache", b"missingCache"),
            (b"strRef", b"multiLvlStrRef"),
            (b"numRef", b"numLit"),
            (
                b"</c:ser>",
                b"<c:errBars><c:plus><c:numRef><c:f>uncached</c:f>"
                b"</c:numRef></c:plus></c:errBars></c:ser>",
            ),
        ):
            with self.subTest(new=new):
                unsupported = replace_chart(source, old, new)
                self.assertEqual(ensure_chart_workbooks(unsupported), unsupported)

    def test_cached_custom_error_ranges_get_distinct_editable_workbook_columns(self):
        error_ranges = """<c:errBars><c:errDir val="y"/><c:errBarType val="both"/>
          <c:errValType val="cust"/>
          <c:plus><c:numRef><c:f>positive</c:f><c:numCache><c:ptCount val="3"/>
          <c:pt idx="0"><c:v>4</c:v></c:pt><c:pt idx="2"><c:v>0</c:v></c:pt>
          </c:numCache></c:numRef></c:plus>
          <c:minus><c:numRef><c:f>negative</c:f><c:numCache><c:ptCount val="3"/>
          <c:pt idx="0"><c:v>2</c:v></c:pt><c:pt idx="2"><c:v>1</c:v></c:pt>
          </c:numCache></c:numRef></c:minus></c:errBars>"""
        source = replace_chart(chart_package(), b"</c:ser>", error_ranges.encode() + b"</c:ser>")
        result = ensure_chart_workbooks(source)
        _, root, _, cells = self.inspect(result)
        self.assertEqual(root.find(".//c:plus/c:numRef/c:f", NS).text, "'Chart Data'!$C$2:$C$4")
        self.assertEqual(root.find(".//c:minus/c:numRef/c:f", NS).text, "'Chart Data'!$D$2:$D$4")
        self.assertEqual(cells["C2"].find("s:v", NS).text, "4")
        self.assertEqual(cells["D4"].find("s:v", NS).text, "1")
        self.assertNotIn("C3", cells)
        self.assertEqual(root.find(".//c:errValType", NS).get("val"), "cust")
        self.assertEqual(ensure_chart_workbooks(result), result)

    def test_sparse_values_extensions_existing_relationships_and_types_survive(self):
        source = chart_package(sparse=True)
        result = ensure_chart_workbooks(source)
        archive, root, _, cells = self.inspect(result)
        self.assertNotIn("B3", cells)
        self.assertEqual(archive.read("ppt/charts/style1.xml"), b"<style>untouched</style>")
        xml = archive.read("ppt/charts/chart1.xml").decode()
        self.assertIn('mc:Ignorable="custom"', xml)
        self.assertIn('xmlns:custom="urn:test:extension"', xml)
        tags = [element.tag.split("}")[-1] for element in root]
        self.assertLess(tags.index("externalData"), tags.index("printSettings"))
        types = ET.fromstring(archive.read("[Content_Types].xml"))
        self.assertEqual(len(types.findall("ct:Override", NS)), 2)
        rels = ET.fromstring(archive.read("ppt/charts/_rels/chart1.xml.rels"))
        self.assertEqual(rels[0].get("Id"), "style")
        self.assertEqual(ensure_chart_workbooks(source), result)

    def test_existing_linked_or_embedded_workbooks_are_not_rewritten(self):
        source = chart_package(external=True)
        self.assertEqual(ensure_chart_workbooks(source), source)

    def test_column_names_and_out_of_bounds_points(self):
        self.assertEqual(
            [column_name(n) for n in [1, 26, 27, 702, 16384]], ["A", "Z", "AA", "ZZ", "XFD"]
        )
        source = chart_package()
        output = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(source)) as archive, zipfile.ZipFile(output, "w") as dest:
            for item in archive.infolist():
                zip_part(
                    dest, item.filename, archive.read(item).replace(b'idx="2"', b'idx="999999999"')
                )
        with self.assertRaises(ValueError):
            ensure_chart_workbooks(output.getvalue())


class ChartSaveTests(ServiceCase):
    def test_wopi_does_not_replace_a_source_with_unresolvable_chart_dependencies(self):
        original = chart_package(external=True)
        file_id = self.upload(original)
        _, ticket = self.grant(file_id)
        session = self.wopi(self.browser(ticket), file_id)
        lock = {"X-WOPI-Override": "LOCK", "X-WOPI-Lock": "chart"}
        self.assertEqual(self.client.post(session, headers=lock).status_code, 200)
        save = {"X-WOPI-Override": "PUT", "X-WOPI-Lock": "chart"}
        for _ in range(2):
            response = self.client.post(
                session.replace("?", "/contents?"),
                headers=save,
                content=chart_package(),
            )
            self.assertEqual(response.status_code, 422)
            self.assertEqual(response.json()["error"], "CHART_FIDELITY_CONFLICT")
        result = self.client.get(f"/api/v1/files/{file_id}/download", headers=self.alpha)
        self.assertEqual(result.content, original)
        details = self.client.get(f"/api/v1/files/{file_id}", headers=self.alpha).json()
        self.assertEqual(details["saveCount"], 0)
        preserved = self.client.get(
            f"/api/v1/files/{file_id}/download?original=true",
            headers=self.alpha,
        )
        self.assertEqual(preserved.content, original)
