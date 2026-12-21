"""Date axes must survive CODE's string-cache export and workbook repair."""

import io
import unittest
import zipfile
from xml.etree import ElementTree as ET

from nexus.chart_dates import date_label
from nexus.chart_export import ensure_chart_workbooks
from tests import test_chart_export as chart_tests
from tests.support import ServiceCase
from tests.test_chart_export import NS, chart_package, replace_chart


def dated_package(pattern="yyyy/m/d", *, external=False, date1904=False):
    payload = chart_package(external=external)
    for old, new in (("一月", "45656"), ("=literal", "45663"), ("Mar", "45670")):
        payload = replace_chart(payload, old.encode(), new.encode())
    payload = replace_chart(payload, b"</c:barChart>", b'<c:axId val="12"/></c:barChart>')
    payload = replace_chart(
        payload,
        b"</c:plotArea>",
        f'<c:catAx><c:axId val="12"/><c:numFmt formatCode="{pattern}" '
        'sourceLinked="1"/></c:catAx></c:plotArea>'.encode(),
    )
    if date1904:
        payload = replace_chart(payload, b"<c:chart>", b'<c:date1904 val="1"/><c:chart>')
    return payload


class ChartDateTests(unittest.TestCase):
    def labels(self, payload):
        with zipfile.ZipFile(io.BytesIO(payload)) as archive:
            root = ET.fromstring(archive.read("ppt/charts/chart1.xml"))
        return [v.text for v in root.findall(".//c:cat/c:strRef/c:strCache/c:pt/c:v", NS)]

    def test_dates_remain_dates_in_both_chart_cache_and_rebuilt_workbook(self):
        source = dated_package()
        result = ensure_chart_workbooks(source)
        expected = ["2024/12/30", "2025/1/6", "2025/1/13"]
        self.assertEqual(self.labels(result), expected)
        _, _, _, cells = chart_tests.ChartExportTests().inspect(result)
        self.assertEqual([cells[f"A{r}"].find("s:is/s:t", NS).text for r in (2, 3, 4)], expected)
        self.assertEqual(cells["B2"].find("s:v", NS).text, "60")
        self.assertEqual(ensure_chart_workbooks(result), result)

    def test_existing_workbooks_and_unrelated_or_unsupported_axes_are_not_changed(self):
        source = dated_package(external=True)
        self.assertEqual(ensure_chart_workbooks(source), source)
        for pattern in ("General", "0.00", "mmm yyyy", "yyyy/m/d hh:mm", "yyyy年m月d日"):
            with self.subTest(pattern=pattern):
                self.assertEqual(
                    self.labels(ensure_chart_workbooks(dated_package(pattern))),
                    ["45656", "45663", "45670"],
                )
        unrelated = replace_chart(
            dated_package(), b'<c:axId val="12"/></c:barChart>', b'<c:axId val="13"/></c:barChart>'
        )
        self.assertEqual(
            self.labels(ensure_chart_workbooks(unrelated)), ["45656", "45663", "45670"]
        )

    def test_mixed_and_already_formatted_categories_are_not_partly_changed(self):
        for value in ("January", "2024/12/30", "1e99999999", "NaN", "60", "45656.5"):
            with self.subTest(value=value):
                source = replace_chart(dated_package(), b"45656", value.encode())
                self.assertEqual(
                    self.labels(ensure_chart_workbooks(source)), [value, "45663", "45670"]
                )

    def test_locale_prefix_and_explicit_1904_epoch(self):
        result = ensure_chart_workbooks(dated_package("[$-409]mm/dd/yyyy"))
        self.assertEqual(self.labels(result)[0], "12/30/2024")
        source = replace_chart(dated_package(date1904=True), b"45656", b"0")
        self.assertEqual(self.labels(ensure_chart_workbooks(source))[0], "1904/1/1")
        self.assertIsNone(date_label("60", "yyyy/m/d", False))


class ChartDateSaveTests(ServiceCase):
    def test_wopi_keeps_dated_source_when_chart_identity_cannot_be_verified(self):
        original = dated_package(external=True)
        file_id = self.upload(original)
        _, ticket = self.grant(file_id)
        session = self.wopi(self.browser(ticket), file_id)
        lock = {"X-WOPI-Override": "LOCK", "X-WOPI-Lock": "dates"}
        self.assertEqual(self.client.post(session, headers=lock).status_code, 200)
        save = {"X-WOPI-Override": "PUT", "X-WOPI-Lock": "dates"}
        for _ in range(2):
            response = self.client.post(
                session.replace("?", "/contents?"), headers=save, content=dated_package()
            )
            self.assertEqual(response.status_code, 422)
            self.assertEqual(response.json()["error"], "CHART_FIDELITY_CONFLICT")
        result = self.client.get(f"/api/v1/files/{file_id}/download", headers=self.alpha)
        self.assertEqual(result.content, original)
        details = self.client.get(f"/api/v1/files/{file_id}", headers=self.alpha).json()
        self.assertEqual(details["saveCount"], 0)
        preserved = self.client.get(
            f"/api/v1/files/{file_id}/download?original=true", headers=self.alpha
        )
        self.assertEqual(preserved.content, original)
