"""No extra data access during serialization. Names are text cells, never formulas."""
from base64 import b64encode
import csv
from io import BytesIO, StringIO
from xml.sax.saxutils import escape
from zipfile import ZIP_DEFLATED, ZipFile


def _rows(report):
    yield ["RADIO ZRD","Ижевск",str(report["start"]),str(report["end"])]
    yield ["Период",*report["labels"].values()]
    for caption,key in (("Всего","total"),("Предыдущий","previous")):
        if report[key]:
            yield [caption,*[report[key][k] for k in report["labels"]]]
    for point in report["points"]:
        yield [point["at"],*[point[key] for key in report["labels"]]]
    for title,items in [("Сейчас",report["now"]),*report["details"].items()]:
        yield [title]
        yield from items.items()
    if report["timeline"]:
        yield ["Версия","Секунда","Комментарии","Эмодзи"]
        for row in report["timeline"]:
            yield [row[k] for k in ("version","second","comments","emoji")]


def _csv(rows):
    buf=StringIO(newline="")
    writer=csv.writer(buf,delimiter=";",quoting=csv.QUOTE_ALL)
    for row in rows:
        writer.writerow(["'"+v if isinstance(v,str) and v.lstrip().startswith(("=","+","-","@"))
                         else v for v in row])
    return buf.getvalue().encode("utf-8-sig")


def _excel(rows):
    buf=BytesIO()
    xml="http://schemas.openxmlformats.org/"
    document=xml+"officeDocument/2006/relationships"
    relations=xml+"package/2006/relationships"
    schema=xml+"spreadsheetml/2006/main"

    def link(kind,target):
        return (f'<Relationships xmlns="{relations}"><Relationship Id="rId1" '
                f'Type="{document}/{kind}" Target="{target}"/></Relationships>')

    def cell(v):
        if v is None:
            return "<c/>"
        if isinstance(v,(float,int)):
            return f"<c><v>{v}</v></c>"
        return '<c t="inlineStr"><is><t>'+escape(str(v))+'</t></is></c>'

    with ZipFile(buf,"w",compression=ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml",f"""<Types xmlns="{xml}package/2006/content-types">
            <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
            <Default Extension="xml" ContentType="application/xml"/>
            <Override PartName="/xl/workbook.xml"
                ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>
            <Override PartName="/xl/worksheets/sheet1.xml"
                ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>
            </Types>""")
        archive.writestr("_rels/.rels",link("officeDocument","xl/workbook.xml"))
        archive.writestr("xl/_rels/workbook.xml.rels",link("worksheet","worksheets/sheet1.xml"))
        archive.writestr("xl/workbook.xml",f'<workbook xmlns="{schema}" xmlns:r="{document}">'
                         '<sheets><sheet name="RADIO ZRD" sheetId="1" r:id="rId1"/></sheets></workbook>')
        data="".join("<row>"+"".join(map(cell,row))+"</row>" for row in rows)
        archive.writestr("xl/worksheets/sheet1.xml",f'<worksheet xmlns="{schema}">'
                         f'<sheetData>{data}</sheetData></worksheet>')
    return buf.getvalue()


def pack(report,fmt):
    content=_csv(_rows(report)) if fmt=="csv" else _excel(_rows(report))
    return {"base64":b64encode(content).decode("ascii")}
