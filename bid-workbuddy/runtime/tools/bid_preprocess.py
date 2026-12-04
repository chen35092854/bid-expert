"""Extract local bid documents with source locations and review flags."""

import argparse
from hashlib import file_digest
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import NamedTemporaryFile, TemporaryDirectory
import xml.etree.ElementTree as ET
from zipfile import BadZipFile, ZipFile


TYPES = {'.pdf', '.docx', '.png', '.jpg', '.jpeg'}
W = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
VISION = Path(__file__).with_name('bid_ocr_vision.swift')


def execute(*args, timeout=90):
    result = subprocess.run(args, capture_output=True, text=True, encoding='utf-8',
                            errors='replace', timeout=timeout, check=False)
    if result.returncode:
        detail = result.stderr.strip().splitlines()
        engine = Path(args[0]).name
        if engine == 'swift':
            message = next((line for line in detail if line.startswith('Vision OCR:')), None)
            raise ValueError(message or '本机 Vision OCR 无法运行，请核对原页或更换本地引擎')
        raise ValueError(detail[-1] if detail else f'{engine} 执行失败')
    return result.stdout


def meaningful(text):
    return sum(ch.isalnum() for ch in text)


def recognize(image, engine, languages, min_chars, work):
    if engine == 'none':
        raise ValueError('未启用 OCR')
    if engine == 'tesseract' or (engine == 'auto' and shutil.which('tesseract')):
        name = 'tesseract'
        text = execute(name, str(image), 'stdout', '-l', languages).strip()
    elif engine == 'vision' or (engine == 'auto' and sys.platform == 'darwin' and shutil.which('swift')):
        name = 'vision'
        cache = Path(work) / '.swift-cache'
        text = execute('swift', '-module-cache-path', str(cache), str(VISION), str(image)).strip()
    else:
        raise ValueError('未找到可用的本机 OCR 引擎')
    if meaningful(text) < min_chars:
        raise ValueError('OCR 返回文字不足，需核对原页')
    return name, text


def ocr_result(unit, image, args, work):
    try:
        name, text = recognize(image, args.ocr, args.languages, args.min_chars, work)
    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
        unit.update(status='manual_review', reason=str(error))
    else:
        unit.update(status='ocr_review', method=name, ocr_text=text,
                    reason='OCR 候选文本，引用关键字段前请核对原页')
    return unit


def pdf_ranges(spec, page_count):
    if not spec:
        return [(1, page_count)]
    ranges = []
    for part in spec.split(','):
        match = re.fullmatch(r'(\d+)(?:-(\d+))?', part.strip())
        if not match:
            raise ValueError(f'页码范围无效：{part}')
        first = int(match[1])
        last = int(match[2] or first)
        if not 1 <= first <= last <= page_count:
            raise ValueError(f'页码超出文件范围：{part}，共 {page_count} 页')
        ranges.append((first, last))
    selected = []
    for first, last in sorted(ranges):
        if selected and first <= selected[-1][1] + 1:
            selected[-1] = (selected[-1][0], max(last, selected[-1][1]))
        else:
            selected.append((first, last))
    return selected


def extract_pdf(path, args):
    info = execute('pdfinfo', str(path))
    match = re.search(r'^Pages:\s+(\d+)', info, re.M)
    if not match:
        raise ValueError('无法获取 PDF 页数')
    total = int(match[1])
    ranges = pdf_ranges(args.pdf_pages, total)
    pages = []
    with TemporaryDirectory(prefix='bid-ocr-') as work:
        for first, last in ranges:
            options = ('pdftotext', '-layout', '-enc', 'UTF-8')
            try:
                result = execute(*options, '-f', str(first), '-l', str(last), str(path), '-')
                chunks = result.removesuffix('\f').split('\f')
            except (OSError, ValueError, subprocess.TimeoutExpired):
                if not shutil.which('pdftotext'):
                    raise
                chunks = []
            if len(chunks) != last - first + 1:
                # Retry by page so one malformed page cannot shift subsequent anchors.
                chunks = []
                for page in range(first, last + 1):
                    try:
                        text = execute(*options, '-f', str(page), '-l', str(page), str(path), '-')
                    except (OSError, ValueError, subprocess.TimeoutExpired):
                        text = ''
                    chunks.append(text.removesuffix('\f'))
            for page, text in enumerate(chunks, first):
                unit = {'page': page, 'method': 'pdf_text', 'text': text.strip('\n'), 'status': 'extracted'}
                if meaningful(text) < args.min_chars or '\ufffd' in text:
                    if args.ocr == 'none':
                        unit.update(status='manual_review', reason='文本层缺失、过少或有替换字符，未启用 OCR')
                    else:
                        prefix = Path(work) / f'page-{page}'
                        try:
                            execute('pdftoppm', '-f', str(page), '-l', str(page), '-r', '175',
                                    '-singlefile', '-png', str(path), str(prefix))
                        except (OSError, ValueError, subprocess.TimeoutExpired) as error:
                            unit.update(status='manual_review', reason=str(error))
                        else:
                            ocr_result(unit, prefix.with_suffix('.png'), args, work)
                pages.append(unit)
    return {'page_count': total, 'selected_pages': ranges, 'units': pages}


def paragraph_text(node):
    tokens = {W + 'tab': '\t', W + 'br': '\n', W + 'cr': '\n'}
    return ''.join((el.text or '') if el.tag == W + 't' else tokens.get(el.tag, '') for el in node.iter())


def attribute(parent, name, attr='val'):
    node = parent.find(W + name)
    return node.get(W + attr) if node is not None else None


def outline_level(style_id, styles, visited=None):
    visited = set() if visited is None else visited
    if style_id in visited or style_id not in styles:
        return None
    visited.add(style_id)
    style = styles[style_id]
    level = attribute(style, 'pPr/' + W + 'outlineLvl')
    name = attribute(style, 'name') or ''
    match = re.fullmatch(r'(?:heading|标题)\s*([1-9])', name, re.I)
    if level is not None:
        return int(level) + 1 if level.isdigit() and int(level) < 9 else None
    if match:
        return int(match[1])
    return outline_level(attribute(style, 'basedOn'), styles, visited)


def docx_blocks(parent):
    for node in parent:
        if node.tag in (W + 'p', W + 'tbl'):
            yield node
        elif node.tag in (W + 'sdt', W + 'sdtContent', W + 'customXml'):
            yield from docx_blocks(node)


def table_rows(table):
    rows = []
    for row in table.findall(W + 'tr'):
        column = int(attribute(row, 'trPr/' + W + 'gridBefore') or 0) + 1
        cells = []
        for cell in row.findall(W + 'tc'):
            span = int(attribute(cell, 'tcPr/' + W + 'gridSpan') or 1)
            merge = cell.find(W + 'tcPr/' + W + 'vMerge')
            blocks = [{'kind': 'paragraph', 'text': paragraph_text(block)}
                      if block.tag == W + 'p' else {'kind': 'table', 'rows': table_rows(block)}
                      for block in docx_blocks(cell)]
            cells.append({'column': column, 'span': span,
                          'vertical_merge': None if merge is None else merge.get(W + 'val', 'continue'),
                          'blocks': blocks})
            column += span
        rows.append({'row': len(rows) + 1, 'cells': cells})
    return rows


def extract_docx(path):
    with ZipFile(path) as archive:
        body = ET.fromstring(archive.read('word/document.xml')).find(W + 'body')
        styles = {}
        if 'word/styles.xml' in archive.namelist():
            styles = {node.get(W + 'styleId'): node
                      for node in ET.fromstring(archive.read('word/styles.xml')).findall(W + 'style')}
    if body is None:
        raise ValueError('Word 无正文结构')
    units = []
    headings = []
    for number, block in enumerate(docx_blocks(body), 1):
        unit = {'block': number, 'status': 'extracted'}
        if block.tag == W + 'tbl':
            unit.update(kind='table', rows=table_rows(block))
        else:
            style = attribute(block, 'pPr/' + W + 'pStyle')
            level = attribute(block, 'pPr/' + W + 'outlineLvl')
            depth = outline_level(style, styles) if level is None else (
                int(level) + 1 if level.isdigit() and int(level) < 9 else None)
            text = paragraph_text(block)
            if depth and text.strip():
                headings = [(n, label) for n, label in headings if n < depth]
                headings.append((depth, text.strip()))
            unit.update(kind='paragraph', text=text, style=style, heading_level=depth,
                        numbering_id=attribute(block, 'pPr/' + W + 'numPr/' + W + 'numId'),
                        numbering_level=attribute(block, 'pPr/' + W + 'numPr/' + W + 'ilvl'))
        media = any(block.find(f'.//{W}{name}') is not None for name in ('drawing', 'pict', 'object'))
        if media:
            unit.update(status='manual_review', reason='含图像或嵌入对象，需回查 Word 原件')
        unit['heading_path'] = [label for _, label in headings]
        units.append(unit)
    return {'units': units, 'location_basis': '文档块与表格行列，Word 页码需按模板实测'}


def extract(path, args):
    item = {'source': str(path), 'name': path.name, 'kind': path.suffix.lower().lstrip('.')}
    try:
        with path.open('rb') as stream:
            item['sha256'] = file_digest(stream, 'sha256').hexdigest()
        if item['kind'] == 'pdf':
            item.update(extract_pdf(path, args))
        elif item['kind'] == 'docx':
            item.update(extract_docx(path))
        else:
            with TemporaryDirectory(prefix='bid-ocr-') as work:
                item['units'] = [ocr_result({'image': 1}, path, args, work)]
        item['status'] = 'extracted' if item['units'] else 'manual_review'
        if not item['units']:
            item['reason'] = '未找到可提取内容'
    except (OSError, ValueError, KeyError, ET.ParseError, BadZipFile, subprocess.TimeoutExpired) as error:
        item.update(status='manual_review', reason=str(error), units=[])
    return item


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('inputs', type=Path, nargs='+')
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--scope', default='', help='本批资料的标的和标包')
    parser.add_argument('--pdf-pages', help='单个 PDF 的 1 基物理页范围，如 104-109,380')
    parser.add_argument('--ocr', choices=('auto', 'none', 'tesseract', 'vision'), default='auto')
    parser.add_argument('--languages', default='chi_sim+eng', help='Tesseract 语言参数')
    parser.add_argument('--min-chars', type=int, default=20, help='PDF 文本层和 OCR 候选的字母数字下限')
    args = parser.parse_args()
    paths = []
    for item in args.inputs:
        if item.is_dir():
            paths.extend(sorted(p for p in item.iterdir() if p.is_file() and p.suffix.lower() in TYPES))
        elif item.is_file() and item.suffix.lower() in TYPES:
            paths.append(item)
        else:
            parser.error(f'找不到输入或格式不支持：{item}')
    paths = list(dict.fromkeys(p.resolve() for p in paths))
    if not paths or args.min_chars < 1:
        parser.error('没有受支持的输入，或最低字数须为正数')
    if args.pdf_pages and sum(p.suffix.lower() == '.pdf' for p in paths) != 1:
        parser.error('--pdf-pages 需对应恰好一个 PDF')
    output = args.output.resolve()
    if output in paths or output.suffix.lower() != '.json':
        parser.error('输出须为独立的 JSON 文件')
    documents = [extract(p, args) for p in paths]
    reviews = []
    for item in documents:
        if item['status'] != 'extracted':
            reviews.append({'source': item['source'], 'reason': item['reason'], 'status': item['status']})
        for unit in item['units']:
            if unit['status'] != 'extracted':
                location = {k: unit[k] for k in ('page', 'block', 'image') if k in unit}
                reviews.append({'source': item['source'], **location,
                                'reason': unit['reason'], 'status': unit['status']})
    output.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode='w', encoding='utf-8', dir=output.parent, delete=False) as stream:
        staging = Path(stream.name)
        try:
            json.dump({'schema': 1, 'scope': args.scope, 'documents': documents,
                       'review_queue': reviews}, stream, ensure_ascii=False, indent=2)
            stream.write('\n')
            stream.close()
            os.replace(staging, output)
        finally:
            staging.unlink(missing_ok=True)
    print(f'{len(documents)} 份文件，{len(reviews)} 条待核记录。输出：{output}')
    return 2 if any(d['status'] != 'extracted' for d in documents) else 0


if __name__ == '__main__':
    raise SystemExit(main())
