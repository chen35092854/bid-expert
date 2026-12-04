"""Merge approved chapter Markdown into a local Word template."""

import argparse
from contextlib import closing
from io import BytesIO
import json
import os
from pathlib import Path
import sqlite3
from tempfile import NamedTemporaryFile
from urllib.parse import unquote, urlsplit
from zipfile import BadZipFile, ZipFile

from docx import Document
from docx.enum.style import WD_STYLE_TYPE
from docx.opc.constants import RELATIONSHIP_TYPE
from docx.opc.exceptions import PackageNotFoundError
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Emu
from markdown_it import MarkdownIt
from markdown_it.tree import SyntaxTreeNode

from bid_workflow import STATE, Workflow, file_hash, under
from init_bid_project import TEMPLATE_DIRECTORY


PARSER = MarkdownIt('commonmark').enable('table')
BODY_MARKER = '{{技术正文}}'
TOC_MARKER = '{{目录}}'


def approved_inputs(root):
    path = under(root, STATE)
    if not path.is_file():
        raise ValueError('项目尚未在 A0 正式入口登记')
    with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as connection:
        row = connection.execute('SELECT data FROM workflow WHERE id = 1').fetchone()
    if not row:
        raise ValueError('缺少 A0 项目状态')
    state = json.loads(row[0])
    flow = Workflow(root, state)
    task = flow.next_task()
    if task['action'] != 'handoff' or not state['chapters']:
        raise ValueError(f'章节尚未全部确认，当前待办：{task["action"]} {task.get("target", "")}')
    targets = (f'body-{chapter}' for chapter in state['chapters'])
    return tuple((flow.path(target), flow.approvable(target)) for target in targets)


def select_template(root, name):
    folder = under(root, TEMPLATE_DIRECTORY)
    if not folder.is_dir():
        raise ValueError(f'缺少模版目录：{TEMPLATE_DIRECTORY}')
    if not name or Path(name).name != name or name.startswith('~$'):
        raise ValueError('请按招标要求核定适用模版，并用 --template 指定文件名')
    template = under(root, f'{TEMPLATE_DIRECTORY}/{name}')
    if template.suffix.lower() not in {'.docx', '.dotx'} or not template.is_file():
        raise ValueError('未在模版目录找到指定的 DOCX 或 DOTX')
    return template


def open_template(path):
    if path.suffix.lower() == '.docx':
        return Document(path)
    package = BytesIO()
    old = b'application/vnd.openxmlformats-officedocument.wordprocessingml.template.main+xml'
    new = b'application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml'
    with ZipFile(path) as source, ZipFile(package, 'w') as target:
        for entry in source.infolist():
            data = source.read(entry)
            if entry.filename == '[Content_Types].xml':
                data = data.replace(old, new)
            target.writestr(entry, data)
    package.seek(0)
    return Document(package)


def find_marker(document, marker):
    matches = [p for p in document.paragraphs if marker in p.text]
    if len(matches) > 1 or (matches and matches[0].text.strip() != marker):
        raise ValueError(f'{marker} 须在模版正文中单独成段且只出现一次')
    if matches and matches[0]._p.xpath('./w:pPr/w:sectPr'):
        raise ValueError(f'{marker} 请放在独立段落，避开 Word 分节符所在段落')
    return matches[0] if matches else None


def append_toc(paragraph):
    for child in list(paragraph._p):
        if child.tag != qn('w:pPr'):
            paragraph._p.remove(child)
    field = OxmlElement('w:fldSimple')
    field.set(qn('w:instr'), 'TOC \\o "1-3" \\h \\z \\u')
    field.set(qn('w:dirty'), 'true')
    paragraph._p.append(field)


def add_inline(paragraph, nodes, source, width, bold=False, italic=False):
    for node in nodes:
        kind = node.type
        if kind in ('strong', 'em'):
            add_inline(paragraph, node.children, source, width, bold or kind == 'strong',
                       italic or kind == 'em')
        elif kind == 'link':
            url = node.attrGet('href') or ''
            start = len(paragraph._p)
            add_inline(paragraph, node.children, source, width, bold, italic)
            if urlsplit(url).scheme in ('http', 'https', 'mailto'):
                link = OxmlElement('w:hyperlink')
                link.set(qn('r:id'), paragraph.part.relate_to(url, RELATIONSHIP_TYPE.HYPERLINK, is_external=True))
                for child in list(paragraph._p)[start:]:
                    link.append(child)
                paragraph._p.append(link)
            elif url:
                paragraph.add_run(f'（{url}）')
        elif kind == 'image':
            link = urlsplit(node.attrGet('src') or '')
            if link.scheme or link.netloc or Path(unquote(link.path)).is_absolute():
                raise ValueError(f'{source.name} 中的图片须使用项目内相对路径')
            path = (source.parent / unquote(link.path)).resolve()
            if not path.is_relative_to(source.parent.parent) or not path.is_file():
                raise ValueError(f'{source.name} 中的项目图片不存在：{link.path}')
            shape = paragraph.add_run().add_picture(str(path))
            if shape.width > width:
                shape.height = Emu(round(shape.height * width / shape.width))
                shape.width = Emu(width)
        else:
            value = '\n' if kind in ('softbreak', 'hardbreak') else node.content
            if value:
                run = paragraph.add_run(value)
                if bold:
                    run.bold = True
                if italic:
                    run.italic = True


class Merge:
    def __init__(self, document):
        self.document = document
        self.anchor = find_marker(document, BODY_MARKER)
        self.body_style = self.anchor.style if self.anchor is not None else None
        default_table = document.styles.default(WD_STYLE_TYPE.TABLE)
        self.table_style = self.style('技术标表格') or (
            default_table if default_table and default_table.name != 'Normal Table' else self.style('Table Grid'))
        toc = find_marker(document, TOC_MARKER)
        if toc is not None:
            append_toc(toc)
        self.width = min(int(section.page_width - section.left_margin - section.right_margin)
                         for section in document.sections)

    def place(self, element):
        if self.anchor is not None:
            self.anchor._p.addprevious(element)

    def style(self, name, fallback=None):
        return name if name in self.document.styles else fallback

    def heading_style(self, level):
        name = f'Heading {level}'
        if name not in self.document.styles:
            style = self.document.styles.add_style(name, WD_STYLE_TYPE.PARAGRAPH)
            style.base_style = self.document.styles['Normal']
            outline = OxmlElement('w:outlineLvl')
            outline.set(qn('w:val'), str(level - 1))
            style.element.get_or_add_pPr().append(outline)
        return name

    def numbering(self, ordered, start):
        root = self.document.part.numbering_part.element
        ids = [int(node.get(qn('w:abstractNumId'))) for node in root.findall(qn('w:abstractNum'))]
        abstract_id = max(ids, default=-1) + 1
        abstract = OxmlElement('w:abstractNum')
        abstract.set(qn('w:abstractNumId'), str(abstract_id))
        level = OxmlElement('w:lvl')
        level.set(qn('w:ilvl'), '0')
        for name, value in (('start', start), ('numFmt', 'decimal' if ordered else 'bullet'),
                            ('lvlText', '%1.' if ordered else '•'), ('lvlJc', 'left')):
            child = OxmlElement(f'w:{name}')
            child.set(qn('w:val'), str(value))
            level.append(child)
        abstract.append(level)
        first_num = root.find(qn('w:num'))
        if first_num is None:
            root.append(abstract)
        else:
            first_num.addprevious(abstract)
        return root.add_num(abstract_id).numId

    def paragraph(self, style=None):
        paragraph = self.document.add_paragraph(style=style)
        self.place(paragraph._p)
        return paragraph

    def render(self, nodes, source, number=None, depth=0, quote=False):
        for node in nodes:
            kind = node.type
            if kind in ('ordered_list', 'bullet_list'):
                num_id = self.numbering(kind == 'ordered_list', int(node.attrGet('start') or 1))
                for item in node.children:
                    self.render(item.children, source, num_id, depth + 1, quote)
            elif kind == 'blockquote':
                self.render(node.children, source, number, depth, True)
            elif kind in ('paragraph', 'heading'):
                style = self.heading_style(int(node.tag[1:])) if kind == 'heading' else (
                    self.style('Quote', self.body_style) if quote else self.body_style)
                paragraph = self.paragraph(style)
                if depth:
                    paragraph.paragraph_format.left_indent = Emu(depth * 260000)
                    if number is not None:
                        paragraph.paragraph_format.first_line_indent = Emu(-150000)
                        props = paragraph._p.get_or_add_pPr().get_or_add_numPr()
                        props.get_or_add_ilvl().val = 0
                        props.get_or_add_numId().val = number
                        number = None
                for inline in node.children:
                    add_inline(paragraph, inline.children, source, self.width)
            elif kind == 'table':
                rows = [row for section in node.children for row in section.children]
                columns = len(rows[0].children)
                table = self.document.add_table(rows=len(rows), cols=columns)
                if self.table_style is not None:
                    table.style = self.table_style
                self.place(table._tbl)
                header = OxmlElement('w:tblHeader')
                table.rows[0]._tr.get_or_add_trPr().append(header)
                for i, row in enumerate(rows):
                    for j, cell in enumerate(row.children):
                        inline_width = max(self.width // columns - 180000, 90000)
                        for inline in cell.children:
                            add_inline(table.cell(i, j).paragraphs[0], inline.children, source, inline_width,
                                       bold=i == 0)
            elif kind in ('code_block', 'fence'):
                self.paragraph(self.style('Code')).add_run(node.content.rstrip('\n'))
            elif kind == 'hr':
                self.paragraph().add_run('────────')
            else:
                raise ValueError(f'{source.name} 包含未支持的 Markdown 结构：{kind}')

    def chapter(self, path):
        markdown = path.read_text(encoding='utf-8-sig')
        self.render(SyntaxTreeNode(PARSER.parse(markdown)).children, path)

    def finish(self):
        if self.anchor is not None:
            self.anchor._p.getparent().remove(self.anchor._p)


def export(root, name=None, output='技术投标文件.docx'):
    root = root.resolve()
    if Path(output).name != output or Path(output).suffix.lower() != '.docx':
        raise ValueError('--output 须为 07-交付 内的 DOCX 文件名')
    destination = under(root, f'07-交付/{output}')
    if destination.exists():
        raise ValueError('交付文件已存在，请指定新的输出文件名')
    template = select_template(root, name)
    version = file_hash(template)
    chapters = approved_inputs(root)
    document = open_template(template)
    merger = Merge(document)
    for path, _ in chapters:
        merger.chapter(path)
    merger.finish()
    with NamedTemporaryFile(dir=destination.parent, suffix='.docx', delete=False) as stream:
        temp = Path(stream.name)
    try:
        document.save(temp)
        if version != file_hash(template) or chapters != approved_inputs(root):
            raise ValueError('导出期间模版或正文版本发生变化，请重试')
        os.link(temp, destination)
    finally:
        temp.unlink(missing_ok=True)
    return destination


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('project', type=Path)
    parser.add_argument('--template', required=True, help='按招标要求选定的模版文件名')
    parser.add_argument('--output', default='技术投标文件.docx', help='07-交付 内的输出文件名')
    args = parser.parse_args()
    try:
        print(f'已导出：{export(args.project, args.template, args.output)}')
    except (OSError, ValueError, sqlite3.Error, BadZipFile, PackageNotFoundError) as error:
        parser.exit(1, f'导出阻塞：{error}\n')


if __name__ == '__main__':
    main()
