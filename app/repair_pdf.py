"""Readable Russian repair report with the original illustrated factory pages appended."""
from html import escape
from io import BytesIO
from pathlib import Path
from threading import Lock
import unicodedata

_FONT_LOCK=Lock()


def fonts():
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    with _FONT_LOCK:
        if 'RepairRegular' in pdfmetrics.getRegisteredFontNames():return
        pairs=[(Path('C:/Windows/Fonts/arial.ttf'),Path('C:/Windows/Fonts/arialbd.ttf')),
               (Path('/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf'),Path('/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf'))]
        for regular,bold in pairs:
            if regular.is_file() and bold.is_file():
                pdfmetrics.registerFont(TTFont('RepairRegular',str(regular)))
                pdfmetrics.registerFont(TTFont('RepairBold',str(bold)))
                pdfmetrics.registerFontFamily('RepairRegular',normal='RepairRegular',bold='RepairBold',italic='RepairRegular',boldItalic='RepairBold')
                return
        raise RuntimeError('Не найден шрифт PDF с поддержкой кириллицы. Установите fonts-dejavu-core.')


def printable(text):
    value=''.join('-' if unicodedata.category(c)=='Co' else c for c in str(text))
    return value.replace('\u00ad','').replace('•','·').replace('–','-').replace('—','-').replace('\u2011','-')


def render_repair_pdf(report,knowledge):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.platypus import SimpleDocTemplate,Paragraph,KeepTogether
    from pypdf import PdfReader,PdfWriter
    from app.knowledge import MANUAL_BY_NAME
    fonts()
    buffer=BytesIO()
    doc=SimpleDocTemplate(buffer,pagesize=A4,rightMargin=42,leftMargin=42,topMargin=48,bottomMargin=44,
                          title='Рекомендации по ремонту '+report['vehicle_id'],author='Цифровой механик')
    body=ParagraphStyle('RepairBody',fontName='RepairRegular',fontSize=10,leading=14,spaceAfter=7,textColor=colors.HexColor('#243b45'))
    title=ParagraphStyle('RepairTitle',parent=body,fontName='RepairBold',fontSize=22,leading=27,spaceAfter=14)
    heading=ParagraphStyle('RepairHeading',parent=body,fontName='RepairBold',fontSize=14,leading=19,spaceBefore=13,spaceAfter=8,keepWithNext=True)
    small=ParagraphStyle('RepairSource',parent=body,fontSize=8,leading=11,textColor=colors.HexColor('#4d656d'))
    source_label=ParagraphStyle('RepairLabel',parent=small,keepWithNext=True)
    def para(text,style=body):return Paragraph(escape(printable(text)).replace('\n','<br/>'),style)
    story=[para('Рекомендации по ремонту',title),para(report['vehicle_id']+' | '+report['vehicle_name']+' | '+report['engine_model']),para('Проверка '+report['session_id']+' · Подготовлено '+report['created_at'][:19].replace('T',' ')+' UTC',small),para(report['notice']),para('Выбранные версии: '+'; '.join(report['selected_causes']))]
    original_pages={}
    for plan in report['plans']:
        story.extend([para(plan['cause'],heading),para(plan['basis'])])
        for index,stage in enumerate(plan['stages'],1):
            story.append(para(str(index)+'. '+stage['title'],heading))
            for action in stage['actions']:story.append(para(action))
            for ref in stage['procedures']:
                story.append(para('Заводская процедура',source_label))
                story.append(para('Заводская таблица приведена в оригинальном виде в приложении. Используйте её строки и примечания вместе.' if ref.get('presentation')=='table' else ref['excerpt']))
                label=ref['manual']+' · физическая страница PDF '+str(ref['pdf_page'])
                story.append(Paragraph('<link href="'+escape(ref['url'],quote=True)+'" color="#087c78">'+escape(label)+'</link>',small))
                original_pages.setdefault((ref['manual'],ref['pdf_page']),ref)
            for gap in stage['gaps']:story.append(para('Уточнить перед выполнением: '+gap,small))
        story.append(para('Детали и расходники',heading))
        for part in plan['parts']:story.append(para(part))
        if plan['general_sources']:
            source_block=[para('Основа типового порядка',heading),para('Общие рекомендации производителя уплотнений не задают нормы для двигателя. Числа и схемы берутся из заводских страниц.',small)]
            for source in plan['general_sources']:source_block.append(Paragraph('<link href="'+escape(source['url'],quote=True)+'" color="#087c78">'+escape(source['title'])+'</link>',small))
            story.append(KeepTogether(source_block))
    story.append(para('Приложение с заводскими страницами',heading))
    story.append(para('После плана приложены оригинальные страницы руководств, использованные выше. Рисунки, порядок обхода крепежа, таблицы и примечания сохранены. Нумерация источника означает физическую страницу исходного PDF.',small))
    for manual,page in original_pages:story.append(para(manual+' - исходная страница PDF '+str(page),small))
    def page_frame(canvas,document):
        canvas.saveState();canvas.setFont('RepairRegular',8);canvas.setFillColor(colors.HexColor('#4d656d'))
        canvas.drawString(42,A4[1]-28,'Цифровой механик · Условный план ремонта')
        canvas.drawString(42,25,report['vehicle_id']+' · '+report['engine_model'])
        canvas.drawRightString(A4[0]-42,25,'План · '+str(document.page));canvas.restoreState()
    doc.build(story,onFirstPage=page_frame,onLaterPages=page_frame)
    buffer.seek(0);writer=PdfWriter();reader=PdfReader(buffer)
    for page in reader.pages:writer.add_page(page)
    writer.add_outline_item(title='План ремонта',page_number=0)
    readers={}
    for (manual,page),ref in original_pages.items():
        meta=MANUAL_BY_NAME.get(manual)
        if meta is None or not knowledge.validate_reference(report['engine_model'],manual,page):raise ValueError('Источник PDF не относится к двигателю отчёта.')
        path=knowledge.resolve_manual(meta.slug)
        if path is None or not path.is_file():raise ValueError('Исходный PDF для приложения недоступен.')
        if manual not in readers:readers[manual]=PdfReader(path)
        source=readers[manual]
        if not 1<=page<=len(source.pages):raise ValueError('Некорректная физическая страница источника.')
        destination=len(writer.pages);writer.add_page(source.pages[page-1]);writer.add_outline_item(title=manual+' · PDF '+str(page),page_number=destination)
    writer.add_metadata({'/Title':'Рекомендации по ремонту '+report['vehicle_id'],'/Author':'Цифровой механик'})
    output=BytesIO();writer.write(output);return output.getvalue()
