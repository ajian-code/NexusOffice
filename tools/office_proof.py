"""Read back the disposable sample files saved by the two browser sessions."""

from io import BytesIO
from xml.etree import ElementTree
from zipfile import ZipFile


def require(ok, reason):
    if not ok:
        raise ValueError(f"候选版本未通过保存校验，{reason}")


def xml(archive, name):
    return ElementTree.fromstring(archive.read(name))


def check_text(archive, name):
    document = xml(archive, name)
    text = "".join(t.text or "" for t in document.iterfind(".//{*}t"))
    bold = []
    for run in document.iterfind(".//{*}r"):
        style = run.find("{*}rPr")
        if style is None:
            continue
        flag = style.find("{*}b")
        if (
            flag is not None and not {"0", "false", "off"}.intersection(flag.attrib.values())
        ) or style.get("b") in ("1", "true"):
            bold.append(run.findtext("{*}t") or "")
    for marker in ("Proof0", "Proof1"):
        require(text.count(marker) == 1, f"{name} 缺少或重复了 {marker}")
        require(marker in "".join(bold), f"{name} 加粗格式丢失")
        if name == "word/document.xml":
            expected = marker + "续写完成" + marker[-1]
            require(text.count(expected) == 1 and "续写X" not in text, "Word 保存后续写或删除失败")


def check_recovery(path):
    with ZipFile(path / "recovered.xlsx") as book:
        cells = {c.get("r"): c for c in xml(book, "xl/worksheets/sheet1.xml").iterfind(".//{*}c")}
        styles = xml(book, "xl/styles.xml")
        for ref, formula, value in [("E15", "C15+D15", "339"), ("E16", "C16*D16", "150192")]:
            cell = cells[ref]
            require(cell.findtext("{*}f") == formula, f"{ref} 恢复公式错误")
            require(cell.findtext("{*}v") == value, f"{ref} 恢复结果错误")
            style = styles.find("{*}cellXfs")[int(cell.get("s", 0))]
            font = styles.find("{*}fonts")[int(style.get("fontId", 0))]
            require(font.find("{*}b") is not None, f"{ref} 恢复格式错误")
    with ZipFile(path / "recovered.pptx") as deck:
        images = [deck.read(n) for n in deck.namelist() if n.startswith("ppt/media/")]
        require(any(img[16:24] == bytes.fromhex("0000007e00000053") for img in images), "图片丢失")
        slide = xml(deck, "ppt/slides/slide3.xml")
        require(slide.find(".//{*}pic") is not None, "图片未关联到幻灯片")
        position = slide.find(".//{*}graphicFrame/{*}xfrm/{*}off")
        require(position is not None and int(position.get("y")) > 457200, "图表移动丢失")
        chart = xml(deck, "ppt/charts/chart2.xml")
        require(chart.find(".//{*}lineChart") is not None, "恢复图表类型错误")
        books = [n for n in deck.namelist() if n.endswith(".xlsx")]
        require(len(books) == 2, "恢复副本缺少图表工作簿")
        for name in books:
            with ZipFile(BytesIO(deck.read(name))) as book:
                sheet = xml(book, "xl/worksheets/sheet1.xml")
                require(sheet.findtext(".//{*}f") == "SUM(B2:B3)", "恢复副本缺少图表公式")


def verify_downloads(path):
    check_recovery(path)
    sheet = "xl/worksheets/sheet1.xml"
    with ZipFile(path / "proof.xlsx") as book:
        cells = {c.get("r"): c for c in xml(book, sheet).iterfind(".//{*}c")}
        formula = cells["A1"].findtext("{*}f") or ""
        require(formula.count("_xlfn.LET(") == 2 and "明细" in formula, "跨表 LET 公式丢失")
        require(cells["A1"].findtext("{*}v") == "1002", "修改引用后跨表 LET 缓存错误")
        require(cells["A2"].findtext("{*}v") == "56020", "协作者输入丢失")
    with ZipFile(path / "proof.docx") as doc:
        check_text(doc, "word/document.xml")
    with ZipFile(path / "proof.pptx") as deck:
        for index in (2, 3):
            check_text(deck, f"ppt/slides/slide{index}.xml")
        books = [
            n for n in deck.namelist() if n.startswith("ppt/embeddings/") and n.endswith(".xlsx")
        ]
        require(len(books) == 2, "复制的图表缺少独立工作簿")
        for name in books:
            with ZipFile(BytesIO(deck.read(name))) as book:
                require(xml(book, sheet).findtext(".//{*}f") == "SUM(B2:B3)", "图表公式丢失")
