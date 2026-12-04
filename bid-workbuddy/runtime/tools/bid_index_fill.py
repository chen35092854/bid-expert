"""Locate review-factor evidence in a frozen PDF and fill the Word index."""

import argparse
from copy import deepcopy
from hashlib import file_digest
import json
from pathlib import Path
import re
from subprocess import TimeoutExpired
import unicodedata
from zipfile import BadZipFile

from docx import Document
from docx.opc.exceptions import PackageNotFoundError
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from markdown_it.tree import SyntaxTreeNode

from bid_export_word import PARSER
from bid_preprocess import execute


HEADERS = ('序号', '评审项', '评审标准', '供应商响应情况', '投标文件对应的页码数')
PENDING = '待核'


def normalize(text):
    value = unicodedata.normalize('NFKC', text)
    return re.sub(r'[\s\u200b\u00ad]+', '', value)


def fingerprint(path):
    with path.open('rb') as stream:
        return file_digest(stream, 'sha256').hexdigest()[:16]


def read_plan(path):
    root = SyntaxTreeNode(PARSER.parse(path.read_text(encoding='utf-8-sig')))
    tables = [node for node in root.children if node.type == 'table']
    matches = []
    for table in tables:
        rows = [[cell.children[0].content for cell in row.children]
                for section in table.children for row in section.children]
        if rows and tuple(map(normalize, rows[0])) == HEADERS:
            matches.append(rows[1:])
    if len(matches) != 1:
        raise ValueError('索引草案中须有且仅有一张符合五列标题的表')
    result = matches[0]
    if not result or len({row[0] for row in result}) != len(result) or any(
        len(row) != 5 or not row[0].strip() or not row[1].strip() for row in result
    ):
        raise ValueError('索引行须有唯一序号、评审项和完整列')
    return result


def locate(anchor, word, pages):
    key = normalize(anchor)
    if len(key) < 4:
        raise ValueError(f'定位文字过短：{anchor}')
    if key not in word:
        return None, f'Word 未找到「{anchor}」'
    hits = [page for page, text in pages.items() if key in text]
    if len(hits) != 1:
        locations = '、'.join(map(str, hits))
        return None, f'PDF 中「{anchor}」' + (f'命中多页（{locations}）' if hits else '未找到')
    return hits[0], None


def collect(plan, mapping, word, pages, offset):
    if not isinstance(mapping, dict) or any(not isinstance(spec, dict) for spec in mapping.values()):
        raise ValueError('定位配置须为以评审序号为键的 JSON 对象')
    extra = mapping.keys() - {row[0] for row in plan}
    if extra:
        raise ValueError(f'定位配置含草案中不存在的序号：{", ".join(sorted(extra))}')
    issues = {}
    result = []
    for sequence, name, criterion, response, _ in plan:
        config = mapping.get(sequence, {})
        locations = config.get('locations', [])
        if not isinstance(locations, list) or any(
            not isinstance(location, dict) or not isinstance(location.get('start'), str)
            or ('end' in location and not isinstance(location['end'], str)) for location in locations
        ):
            raise ValueError(f'评审项 {sequence} 的 locations 须以 start、end 记录定位文字')
        ranges = []
        errors = []
        for location in locations:
            start, error = locate(location['start'], word, pages)
            end, last_error = locate(location.get('end', location['start']), word, pages)
            errors.extend(dict.fromkeys(err for err in (error, last_error) if err))
            if start is not None and end is not None:
                if end < start or start + offset < 1:
                    errors.append(f'起止页或页码偏移无效：{start}–{end}')
                else:
                    ranges.append((start + offset, end + offset))
        if not locations or errors:
            issues[sequence] = '；'.join(errors) or config.get('reason', '未登记可用的正文或证明定位')
            page_text = PENDING
            response = config.get('pending_response', '待核对实际响应及证明位置')
        else:
            spans = sorted(set(ranges))
            page_text = '见投标文件第 ' + '、'.join(str(start) if start == end else f'{start}–{end}'
                                                 for start, end in spans) + ' 页'
            response = config.get('response', response)
        result.append([sequence, name, criterion, response, page_text])
    return result, issues


def index_table(document):
    tables = [table for table in document.tables if table.rows
              and tuple(normalize(cell.text) for cell in table.rows[0].cells) == HEADERS]
    if len(tables) != 1:
        raise ValueError('Word 中须有且仅有一张符合五列标题的评审因素索引表')
    return tables[0]


def set_text(cell, text):
    paragraph = cell.paragraphs[0]
    if paragraph.runs:
        paragraph.runs[0].text = text
        for run in paragraph.runs[1:]:
            run.text = ''
    else:
        paragraph.add_run(text)
    for extra in cell.paragraphs[1:]:
        extra._p.getparent().remove(extra._p)


def fill(template, rows, output):
    document = Document(template)
    table = index_table(document)
    existing = list(table.rows)[1:]
    if not existing or any(len(row.cells) != 5 or len({cell._tc for cell in row.cells}) != 5 for row in existing):
        raise ValueError('索引模版须提供五列未合并的样例行')
    slots = [row for row in existing if row.cells[0].text.strip()]
    exemplar = deepcopy((slots or existing)[-1]._tr)
    for row in list(existing):
        if normalize(row.cells[1].text) in {'....', '...', '……'} and not row.cells[0].text.strip():
            table._tbl.remove(row._tr)
            existing.remove(row)
    for row in existing[len(rows):]:
        table._tbl.remove(row._tr)
    for _ in range(len(existing), len(rows)):
        table._tbl.append(deepcopy(exemplar))
    for row, values in zip(list(table.rows)[1:], rows):
        for cell, text in zip(row.cells, values):
            set_text(cell, text)
        row_props = row._tr.get_or_add_trPr()
        if row_props.find(qn('w:cantSplit')) is None:
            row_props.append(OxmlElement('w:cantSplit'))
        sequence_cell = row.cells[0]._tc.get_or_add_tcPr()
        if sequence_cell.find(qn('w:noWrap')) is None:
            sequence_cell.append(OxmlElement('w:noWrap'))
        margins = sequence_cell.find(qn('w:tcMar'))
        if margins is None:
            margins = OxmlElement('w:tcMar')
            sequence_cell.append(margins)
        for tag in ('left', 'right'):
            edge = margins.find(qn(f'w:{tag}'))
            if edge is None:
                edge = OxmlElement(f'w:{tag}')
                margins.append(edge)
            edge.set(qn('w:w'), '35')
            edge.set(qn('w:type'), 'dxa')
    header = table.rows[0]._tr.get_or_add_trPr()
    if header.find(qn('w:tblHeader')) is None:
        header.append(OxmlElement('w:tblHeader'))
    with output.open('xb') as stream:
        document.save(stream)


def compare(path, rows):
    actual = [[cell.text.strip() for cell in row.cells] for row in index_table(Document(path)).rows][1:]
    if [(r[0], r[1]) for r in actual] != [(r[0], r[1]) for r in rows]:
        raise ValueError('索引的评审项或顺序与草案不一致')
    return {wanted[0]: (current[4], wanted[4]) for current, wanted in zip(actual, rows)
            if current[4] != wanted[4]}


def make_report(args, rows, issues, changes):
    def clean(value):
        return str(value).replace('|', '\\|').replace('\n', ' ')
    mode = '索引复核' if args.verify_index else '初次回填'
    ready = sum(row[0] not in issues and row[0] not in changes for row in rows)
    result = '所有索引页码均已定位并复核' if args.verify_index and ready == len(rows) else (
        '存在未定位或发生变化的索引项' if issues or changes else '已回填，待插入后复核')
    lines = ['# 评审因素索引与交付核对报告', '',
             f'**本轮为{mode}。{result}。** 本轮可定位且无页码差异 {ready}/{len(rows)} 项。', '',
             '页码以对应 PDF 物理页为坐标。输入 Word 应与 PDF 为同一排版版本，两份输入分别登记指纹。'
             '审批、证明真实性及终稿提交状态由 A5 与负责人核定。', '',
             '| 输入 | 文件名 | SHA-256 前 16 位 |', '| --- | --- | --- |']
    for label, path in [('排版 Word', args.word), ('排版 PDF', args.pdf), ('索引草案', args.plan),
                        ('定位配置', args.map), ('索引表式或待核索引', args.verify_index or args.template)]:
        lines.append(f'| {label} | {clean(path.name)} | {fingerprint(path)} |')
    lines.extend(['', f'自物理第 {args.body_start} 页开始定位，显示页码偏移为 {args.offset}。', '',
                  '| 序号 | 评审项 | 当前定位 | 说明 |', '| --- | --- | --- | --- |'])
    for sequence, name, _, _, page in rows:
        note = issues.get(sequence, '已定位')
        if sequence in changes:
            old, new = changes[sequence]
            note += f'。索引原值「{old}」，现应为「{new}」'
        lines.append('| ' + ' | '.join(map(clean, (sequence, name, page, note))) + ' |')
    lines.extend(['', '索引插入或更改后，从同一成稿重新导出 PDF 再复核。版式变化时，按新定位结果更新索引。', ''])
    with args.report.open('x', encoding='utf-8') as stream:
        stream.write('\n'.join(lines))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('word', 'pdf', 'plan', 'map', 'report'):
        parser.add_argument(f'--{name}', required=True, type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--template', type=Path)
    mode.add_argument('--verify-index', type=Path)
    parser.add_argument('--output', type=Path)
    parser.add_argument('--body-start', type=int, default=1)
    parser.add_argument('--offset', type=int, default=0)
    args = parser.parse_args()
    if bool(args.template) != bool(args.output) or args.body_start < 1:
        parser.error('初次回填需要 --template 与 --output，复核仅指定 --verify-index；起始页须大于 0')
    if args.report.exists() or (args.output and args.output.exists()):
        parser.error('输出文件已存在，请指定新路径')
    if args.output and args.output.resolve() == args.report.resolve():
        parser.error('索引稿和报告须使用不同路径')
    try:
        plan = read_plan(args.plan)
        mapping = json.loads(args.map.read_text(encoding='utf-8'))
        word = Document(args.word)
        paragraphs = [p.text for p in word.paragraphs]
        paragraphs.extend(cell.text for table in word.tables for row in table.rows for cell in row.cells)
        text = normalize('\n'.join(paragraphs))
        pages = execute('pdftotext', '-layout', '-enc', 'UTF-8', str(args.pdf), '-').removesuffix('\f').split('\f')
        if args.body_start > len(pages):
            raise ValueError('PDF 正文起始页超出文件范围')
        eligible = {i: normalize(page) for i, page in enumerate(pages, 1) if i >= args.body_start}
        rows, issues = collect(plan, mapping, text, eligible, args.offset)
        changes = compare(args.verify_index, rows) if args.verify_index else {}
        if args.template:
            fill(args.template, rows, args.output)
        make_report(args, rows, issues, changes)
    except (OSError, ValueError, KeyError, TypeError, TimeoutExpired, BadZipFile, PackageNotFoundError) as error:
        parser.exit(1, f'索引处理失败：{error}\n')
    if issues or changes:
        print(f'完成核对，待核 {len(issues)} 项，页码差异 {len(changes)} 项。{args.report}')
        return 2
    print(f'已处理 {len(rows)} 项。{args.report}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
