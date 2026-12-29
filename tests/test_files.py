"""Text from the files people have, and from files that are broken or nasty."""

import base64
import io
import sys
import time
import tracemalloc
import unittest
import zipfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from manyhands import server  # noqa: E402
from tests.pace import SLOW  # noqa: E402
from manyhands.files import CannotRead, read_text  # noqa: E402

W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
S = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
O = " ".join(f'xmlns:{n}="urn:oasis:names:tc:opendocument:xmlns:{n}:1.0"' for n in ("office", "table", "text"))


def box(**parts):
    raw = io.BytesIO()
    with zipfile.ZipFile(raw, "w", zipfile.ZIP_DEFLATED) as out:
        for name, text in parts.items():
            out.writestr(name.replace("__", "/").replace("_x", ".x"), text)
    return raw.getvalue()


def pdf(line):
    """A tiny but correct PDF with one line of text."""
    parts = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
             b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 200] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
             b"", b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    text = f"BT /F1 12 Tf 20 100 Td ({line}) Tj ET".encode()
    parts[3] = b"<< /Length %d >>\nstream\n%s\nendstream" % (len(text), text)
    out, places = b"%PDF-1.4\n", []
    for number, body in enumerate(parts, 1):
        places.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    start = len(out)
    out += b"xref\n0 6\n0000000000 65535 f \n" + b"".join(b"%010d 00000 n \n" % p for p in places)
    return out + b"trailer << /Size 6 /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF" % start


class Files(unittest.TestCase):
    def test_encodings(self):
        text = "\u021aara are \u0219ase \u00eentreb\u0103ri"
        self.assertEqual(read_text("a.txt", text.encode("utf-8")), text)
        self.assertEqual(read_text("a.txt", text.encode("utf-8-sig")), text)
        self.assertEqual(read_text("a.txt", text.encode("utf-16")), text)
        old = "\u0162ara are \u015fase"
        self.assertEqual(read_text("a.txt", old.encode("cp1250")), old)
        self.assertEqual(read_text("a.txt", "caf\u00e9 d\u00e9j\u00e0".encode("cp1252")), "caf\u00e9 d\u00e9j\u00e0")
        self.assertEqual(read_text("a.csv", b"a,b\r\n1,2\r\n"), "a,b\n1,2\n")

    def test_old_files_of_many_languages(self):
        """The same byte is a Polish letter in one old table of Windows and a small 3 in the other, and no file says which."""
        for table, texts in (("cp1252", (
                         "Gasverbrauch 2025: 1.840 m\xb3, Preis 0,12 \u20ac/kWh, Wohnfl\xe4che 92 m\xb2, Stra\xdfe 5",
                         "Der Raum hat 45 m\xb3 Luft; bei 21 \xb0C.",
                         "The deposit is \xa3900 and covers 45 m\xb3 of storage.",
                         "Vous \xeates \xe0 l'h\xf4tel; la fen\xeatre est ferm\xe9e.",
                         "Les s\u0153urs \xe9taient pr\xeates.",
                         "Voc\xea n\xe3o p\xf4de vir \xe0s tr\xeas horas.",
                         "A\xf1o nuevo, piso n\xba 12, \xbfcu\xe1ndo vienes, se\xf1ora Mu\xf1oz?",
                         "Citt\xe0, perch\xe9, pi\xf9, 1\xba piano",
                         "\xc9\xe9n caf\xe9, na\xefef",
                         "R\xf8dgr\xf8d med fl\xf8de, bl\xe5b\xe6r og \xe6ble")),
                     ("cp1250", (
                         "Ora\u015ful \u015etef\u0103ne\u015fti \u015fi pre\u0163ul casei",
                         "BUCURE\u015eTI, STR. \u015eTEFAN CEL MARE, SUPRAFA\u0162\u0102 80 MP",
                         "A\u015f vrea s\u0103 v\u0103d casa",
                         "Dzi\u0119kuj\u0119, b\u0119dzie si\u0119 dzia\u0142o",
                         "By\u0142 tam ko\u0144 i ma\u0142a \u0142\xf3d\u017a",
                         "Towar;Cena\nChleb;4,50 z\u0142\nKawa;25,00 z\u0142",
                         "P\u0159\xedli\u0161 \u017elu\u0165ou\u010dk\xfd k\u016f\u0148 \xfap\u011bl",
                         "\xc1rv\xedzt\u0171r\u0151 t\xfck\xf6rf\xfar\xf3g\xe9p",
                         "Ku\u0107a na moru, \u010da\u0161\u0107a")),
                     ("cp1251", ("\u041f\u0440\u0438\u0432\u0435\u0442, \u043a\u0430\u043a \u0434\u0435\u043b\u0430? \u0421\u0435\u0433\u043e\u0434\u043d\u044f \u0445\u043e\u0440\u043e\u0448\u0430\u044f \u043f\u043e\u0433\u043e\u0434\u0430.",)), ("cp1253", ("\u039a\u03b1\u03bb\u03b7\u03bc\u03ad\u03c1\u03b1, \u03c4\u03b9 \u03ba\u03ac\u03bd\u03b5\u03b9\u03c2 \u03c3\u03ae\u03bc\u03b5\u03c1\u03b1;",))):
            for text in texts:
                self.assertEqual(read_text("a.txt", text.encode(table)), text, table)

    def test_word(self):
        body = (f'<w:document {W}><w:body><w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>Rent</w:t></w:r></w:p>'
                '<w:p><w:r><w:t>It is </w:t></w:r><w:r><w:t>450 euro.</w:t></w:r></w:p>'
                '<w:tbl><w:tr><w:tc><w:p><w:r><w:t>May</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>450</w:t></w:r></w:p></w:tc></w:tr></w:tbl></w:body></w:document>')
        self.assertEqual(read_text("c.docx", box(word__document_xml=body)), "# Rent\n\nIt is 450 euro.\n\nMay\t450")

    def test_excel(self):
        sheet = (f'<worksheet {S}><sheetData><row r="1"><c r="A1" t="s"><v>0</v></c><c r="C1" t="s"><v>1</v></c></row>'
                 '<row r="2"><c r="A2"><v>7.5</v></c><c r="C2" t="inlineStr"><is><t>ok</t></is></c></row></sheetData></worksheet>')
        words = f"<sst {S}><si><t>Sum</t></si><si><r><t>No</t></r><r><t>te</t></r></si></sst>"
        self.assertEqual(read_text("t.xlsx", box(xl__workbook_xml=f"<workbook {S}/>", xl__sharedStrings_xml=words, xl__worksheets__sheet1_xml=sheet)),
                         "Sum\t\tNote\n7.5\t\tok")

    def test_excel_with_days_formats_and_sheets(self):
        """45659 is a day in Excel, and 884.16999999999996 is the 884.17 that the person sees."""
        rel = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
        styles = (f'<styleSheet {S}><numFmts count="2"><numFmt numFmtId="164" formatCode="dd/mm/yyyy\\ hh:mm"/><numFmt numFmtId="165" formatCode="[Red]#,##0.00\\ [$lei-418]"/></numFmts>'
                  '<cellXfs><xf numFmtId="0"/><xf numFmtId="14"/><xf numFmtId="164"/><xf numFmtId="165"/><xf numFmtId="9"/><xf numFmtId="20"/></cellXfs></styleSheet>')

        def sheet(*rows):
            cells = [[f'<c r="{chr(65 + k)}{i}" ' + (f't="inlineStr"><is><t>{v}</t></is></c>' if isinstance(v, str) else f's="{v[1]}"><v>{v[0]}</v></c>') for k, v in enumerate(row)] for i, row in enumerate(rows, 1)]
            return f"<worksheet {S}><sheetData>" + "".join(f'<row r="{i}">{"".join(row)}</row>' for i, row in enumerate(cells, 1)) + "</sheetData></worksheet>"

        def book(sheets, more=""):
            names = "".join(f'<sheet name="{name}" sheetId="{i}" r:id="rId{i}"{hidden}/>' for i, (name, hidden, _) in enumerate(sheets, 1))
            links = "".join(f'<Relationship Id="rId{i}" Target="worksheets/sheet{i}.xml"/>' for i in range(1, len(sheets) + 1))
            return box(**{"xl/workbook.xml": f"<workbook {S} {rel}>{more}<sheets>{names}</sheets></workbook>", "xl/styles.xml": styles,
                          "xl/_rels/workbook.xml.rels": f'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">{links}</Relationships>',
                          **{f"xl/worksheets/sheet{i}.xml": text for i, (_, _, text) in enumerate(sheets, 1)}})
        may = sheet(["Day", "Shop", "Sum", "VAT", "At"], [(45659, 1), "Lidl", ("884.16999999999996", 3), (0.19, 4), (0.75, 5)], [("45660.5", 2), "OMV", (-12, 3), (0.05, 4), (0.25, 5)])
        self.assertEqual(read_text("a.xlsx", book([("May", "", may)])), "Day\tShop\tSum\tVAT\tAt\n2025-01-02\tLidl\t884.17 lei\t19%\t18:00\n2025-01-03 12:00\tOMV\t-12 lei\t5%\t06:00")
        june = sheet(["Day", "Shop", "Sum"], [(45661, 1), "Aldi", (5, 0)])
        text = read_text("a.xlsx", book([("May", "", sheet(["Day", "Shop", "Sum"], [(45659, 1), "Lidl", (9, 0)])), ("Old", ' state="hidden"', june), ("June", "", june)]))
        self.assertEqual(text, "# May\nDay\tShop\tSum\n2025-01-02\tLidl\t9\n\n# June\nDay\tShop\tSum\n2025-01-04\tAldi\t5", "what the person cannot see is not read")
        self.assertIn("2024-01-01", read_text("a.xlsx", book([("A", "", sheet(["Day"], [(43830, 1)]))], '<workbookPr date1904="1"/>')), "Excel for Mac once counted from 1904")

    def test_libreoffice(self):
        names = ('xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0" '
                 'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0"')

        def row(*cells):
            return ("<table:table-row>" + "".join(f'<table:table-cell office:value-type="{kind}" {more}><text:p>{text}</text:p></table:table-cell>' for kind, text, more in cells) +
                    '<table:table-cell table:number-columns-repeated="1019"/></table:table-row>')
        rows = row(("string", "Day", ""), ("string", "Sum", ""), ("string", "VAT", "")) + "".join(
            row(("date", f"0{i}.01.2025", f'office:date-value="2025-01-0{i}"'), ("currency", f"{i},50 lei", f'office:value="{i}.5" office:currency="RON"'), ("percentage", "15%", 'office:value="0.15"')) for i in (1, 2, 2))
        text = read_text("b.ods", box(content_xml=f'<office:document-content {names}><office:body><office:spreadsheet><table:table table:name="A">{rows}'
                                      '<table:table-row table:number-rows-repeated="1048570"><table:table-cell table:number-columns-repeated="1023"/></table:table-row>'
                                      '</table:table></office:spreadsheet></office:body></office:document-content>'))
        lines = text.split("\n")
        self.assertEqual((len(lines), lines[0]), (4, "Day\tSum\tVAT"), "two equal rows stay two rows, and a million empty ones are no rows")
        self.assertTrue(all(line.startswith("2025-01-0") and ("1.5" in line or "2.5" in line or ",50" in line) for line in lines[1:]), text)

    def test_web_page(self):
        page = b"<!DOCTYPE html><html><head><title>x</title><style>p{}</style></head><body><h2>Menu</h2><p>Soup &amp; bread<br>12 lei</p><script>alert(1)</script><table><tr><td>a</td><td>b</td></tr></table></body></html>"
        self.assertEqual(read_text("m.html", page), "## Menu\n\nSoup & bread\n12 lei\n\na\tb")

    @unittest.skipUnless(sys.platform == "darwin", "uses the PDF reader of macOS")
    def test_pdf(self):
        self.assertIn("The rent is 450 euro", read_text("c.pdf", pdf("The rent is 450 euro")))
        with self.assertRaises(CannotRead):
            read_text("c.pdf", b"%PDF-1.4 broken")

    def test_what_cannot_be_read(self):
        bomb = '<!DOCTYPE x [<!ENTITY a "aaaaaaaaaa">' + "".join(f'<!ENTITY {chr(98 + i)} "&{chr(97 + i)};{"&" + chr(97 + i) + ";"}">' for i in range(20)) + f"]><w:document {W}>&u;</w:document>"
        start = time.monotonic()
        for name, data in {"a.docx": b"PK\x03\x04 broken", "b.docx": box(word__document_xml=bomb), "c.zip": box(x_xml="<a/>"), "d.doc": b"\xd0\xcf\x11\xe0abc",
                           "e.png": b"\x89PNG\x00\x00\x00", "f.txt": b"  \n ", "g.docx": box(word__document_xml="<w:broken")}.items():
            with self.subTest(name):
                with self.assertRaises(CannotRead):
                    read_text(name, data)
        self.assertLess(time.monotonic() - start, 2 * SLOW)

    def refused_small(self, name, data):
        """Too long, and seen before the text is built."""
        self.assertLess(len(data), 5000)
        tracemalloc.start()
        try:
            with self.assertRaisesRegex(CannotRead, "too long"):
                read_text(name, data)
            self.assertLess(tracemalloc.get_traced_memory()[1], 40 * 1024 ** 2)
        finally:
            tracemalloc.stop()

    def test_small_files_that_grow(self):
        cells = "".join(f'<c r="A{i}" t="s"><v>0</v></c>' for i in range(1, 31))
        for sheet in (f"<row>{cells}</row>", "".join(f"<row>{cell}</c></row>" for cell in cells.split("</c>")[:-1])):
            self.refused_small("a.xlsx", box(xl__workbook_xml=f"<workbook {S}/>", xl__sharedStrings_xml=f"<sst {S}><si><t>{'x' * 1_000_000}</t></si></sst>",
                                             xl__worksheets__sheet1_xml=f"<worksheet {S}><sheetData>{sheet}</sheetData></worksheet>"))
        row = '<table:table-row table:number-rows-repeated="1000"><table:table-cell table:number-columns-repeated="500"><text:p>x</text:p></table:table-cell></table:table-row>'
        for kind, tables in (("spreadsheet", f"<table:table>{row * 25}</table:table>"), ("spreadsheet", f"<table:table>{row * 5}</table:table>" * 5), ("text", f"<table:table>{row * 5}</table:table>" * 5)):
            self.refused_small("a.ods", box(content_xml=f'<office:document-content {O}><office:body><office:{kind}>{tables}</office:{kind}></office:body></office:document-content>'))

    def test_paragraphs_inside_each_other(self):
        """Each one gives the text of all that are in it."""
        nest = "<w:p>" * 60 + f"<w:t>{'x' * 1_000_000}</w:t>" + "</w:p>" * 60
        self.refused_small("a.docx", box(word__document_xml=f"<w:document {W}><w:body><w:tbl><w:tr><w:tc>{nest}</w:tc></w:tr></w:tbl></w:body></w:document>"))
        self.refused_small("a.pptx", box(ppt__presentation_xml="<a/>", ppt__slides__slide1_xml=f"<w:x {W}>{nest}</w:x>"))

    def test_a_note_far_to_the_right(self):
        """It must not make a long table unreadable: nobody wrote the empty cells."""
        def book(rows):
            cells = "".join(f'<row><c r="A{i}"><v>{i}</v></c><c r="B{i}"><v>7</v></c></row>' for i in range(2, rows + 1))
            return box(xl__workbook_xml=f"<workbook {S}/>", xl__worksheets__sheet1_xml=f'<worksheet {S}><sheetData><row r="1"><c r="SF1" t="inlineStr"><is><t>note</t></is></c></row>{cells}</sheetData></worksheet>')
        lines = read_text("a.xlsx", book(50_000)).split("\n")
        self.assertEqual((len(lines), lines[0], lines[-1]), (50_000, "\t" * 499 + "note", "50000\t7"))
        self.assertEqual({line.count("\t") for line in read_text("a.xlsx", book(20)).split("\n")}, {499}, "a small table has the same columns in every row")
        rows = "".join(f'<row><c r="A{i}"><v>{i}</v></c><c r="B{i}"><v>7</v></c>' + (f'<c r="C{i}"><v>1</v></c>' if i % 2 else "") + "</row>" for i in range(2, 50_001))
        text = read_text("a.xlsx", box(xl__workbook_xml=f"<workbook {S}/>", xl__worksheets__sheet1_xml=f'<worksheet {S}><sheetData><row><c r="SF1"><v>5</v></c></row>{rows}</sheetData></worksheet>'))
        self.assertEqual({line.count("\t") for line in text.split("\n")[1:]}, {2}, "the other rows still have the same columns")

    def test_empty_cells_at_the_end_cost_nothing(self):
        rows = "".join(f'<table:table-row><table:table-cell office:value-type="float" office:value="{i}"/><table:table-cell table:number-columns-repeated="1019"/></table:table-row>' for i in range(45_000))
        text = read_text("a.ods", box(content_xml=f"<office:document-content {O}><office:body><office:spreadsheet><table:table>{rows}</table:table></office:spreadsheet></office:body></office:document-content>"))
        self.assertEqual(text.count("\n"), 44_999)

    def test_damaged_and_odd_files(self):
        """The page keeps a file that ended in an error of the program (500) and sends it again with every message."""
        good = box(word__document_xml=f"<w:document {W}><w:body>" + "".join(f"<w:p><w:r><w:t>Line {i * 7919 % 10007}</w:t></w:r></w:p>" for i in range(500)) + "</w:body></w:document>")
        middle = len(good) // 2
        bad = good[:middle] + b"\xff" * 64 + good[middle + 64:]
        with self.assertRaisesRegex(CannotRead, "^a.docx: this file is damaged"):
            read_text("a.docx", bad)

        def code(data):
            with self.assertRaises(server.Refused) as no:
                server.Texts().of([{"name": "a.docx", "data": data}])
            self.assertIn("a.docx", str(no.exception))
            return no.exception.code
        self.assertEqual((code(base64.b64encode(bad).decode()), code("%%%"), code(7), code("\ud800")), (422, 400, 400, 400))
        try:
            self.assertIn("hi", read_text("a.html", b"<html><![foo[ x ]]><p>hi"))
        except CannotRead:
            pass                                             # Python 3.9 gives up here
        for problem in (IndexError("x"), ValueError("x"), MemoryError()):
            with mock.patch.object(server, "read_text", side_effect=problem):
                self.assertEqual(code(base64.b64encode(good).decode()), 422)


if __name__ == "__main__":
    unittest.main()
