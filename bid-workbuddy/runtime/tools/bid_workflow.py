"""Manage local technical-bid handoffs and version-bound approvals."""

import argparse
from functools import cached_property
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3

from init_bid_project import TEMPLATE_DIRECTORY, initialize


STATE = '00-项目控制/workflow.sqlite3'
FILES = {
    'intake': '00-项目控制/资料登记.md',
    'requirements': '02-需求与事实/需求与事实.md',
    'strategy': '03-响应策略/响应策略.md',
}
ROLES = {
    'intake': ('A0', ['bid-workflow-coordination']),
    'requirements': ('A1', ['bid-requirements-extraction', 'bid-evidence-mapping']),
    'strategy': ('A2', ['bid-response-planning']),
    'outline': ('A3', ['bid-response-planning']),
    'body': ('A4', ['bid-chapter-writing', 'technical-bid-writing-style']),
}
REVIEW = {
    'outline': ('bid-outline-review', '建议提交用户确认', {'修订后复审', '部分待核'}),
    'body': ('bid-independent-review', '可进入下一阶段', {'退修后复核', '待补证'}),
}


def digest(value):
    return sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def under(root, name):
    path = root / name
    if path.resolve() != path:
        raise ValueError(f'受控路径不能经过符号链接：{name}')
    return path


def file_hash(path):
    data = path.read_bytes() if path.is_file() else b''
    if not data.strip():
        raise ValueError(f'缺少或没有内容：{path.name}')
    return sha256(data).hexdigest()


def stage_and_chapter(target):
    stage, _, chapter = target.partition('-')
    return stage, chapter


class Workflow:
    def __init__(self, root, state):
        self.root = root
        self.state = state

    def path(self, target):
        stage, chapter = stage_and_chapter(target)
        if target in FILES:
            return under(self.root, FILES[target])
        if stage not in REVIEW or chapter not in self.state['chapters']:
            raise ValueError(f'未知流程目标：{target}')
        folder = under(self.root, '04-章节纲要' if stage == 'outline' else '05-章节正文')
        label = '纲要' if stage == 'outline' else '正文'
        legacy = folder / f'{chapter}.md'
        candidates = [path for path in folder.glob(f'{chapter}-?*.md')
                      if (path.is_file() or path.is_symlink()) and
                      (stage == 'outline' or path.name != f'{chapter}-自查.md')]
        if legacy.is_file() or legacy.is_symlink():
            candidates.append(legacy)
        if len(candidates) > 1:
            names = '、'.join(sorted(path.name for path in candidates))
            raise ValueError(f'同一章号只能保留一份当前{label}：{names}')
        if candidates:
            return under(self.root, candidates[0].relative_to(self.root))
        if stage == 'body':
            outline = self.path(f'outline-{chapter}')
            return under(self.root, folder.relative_to(self.root) / outline.name)
        inputs = under(self.root, '03-响应策略/章节需求理解')
        names = [path.name for path in inputs.glob(f'{chapter}-?*.md') if path.is_file()]
        if len(names) > 1:
            raise ValueError(f'同一章号存在多份章节需求理解：{"、".join(sorted(names))}')
        return under(self.root, folder.relative_to(self.root) / (names[0] if names else legacy.name))

    def review_path(self, target):
        stage, chapter = stage_and_chapter(target)
        label = '纲要' if stage == 'outline' else '正文'
        return under(self.root, f'06-审查记录/{chapter}-{label}审查.md')

    @cached_property
    def source_version(self):
        folder = under(self.root, '01-原始资料')
        templates = self.root / TEMPLATE_DIRECTORY
        sources = {str(p.relative_to(folder)): file_hash(under(folder, p.relative_to(folder)))
                   for p in sorted(folder.rglob('*'))
                   if not p.is_relative_to(templates) and p.is_file() and not p.name.startswith('.')}
        if not sources:
            raise ValueError('请先放入本项目原始资料')
        return digest(sources)

    def context(self, target):
        stage, chapter = stage_and_chapter(target)
        if stage == 'intake':
            return self.source_version
        upstream = {'requirements': 'intake', 'strategy': 'requirements', 'outline': 'strategy'}
        dependency = upstream.get(stage, f'outline-{chapter}')
        snapshot = self.approvable(dependency)
        if not self.accepted(dependency, snapshot):
            raise ValueError(f'上游尚未放行或版本已失效：{dependency}')
        return digest([snapshot, self.state['chapters']]) if stage == 'strategy' else snapshot

    def accepted(self, target, snapshot):
        return (self.state['approved'].get(target) == snapshot or
                self.state.get('batch', {}).get('passed', {}).get(target) == snapshot)

    def draft(self, target):
        current = digest([target, self.context(target), file_hash(self.path(target))])
        if self.state['drafts'].get(target) != current:
            raise ValueError(f'成果尚未提交或版本已变更：{target}')
        return current

    def review(self, target, draft):
        stage, _ = stage_and_chapter(target)
        path = self.review_path(target)
        lines = [line.strip() for line in path.read_text(encoding='utf-8').splitlines()] if path.is_file() else []
        version = [line for line in lines if line.startswith('受审快照：')]
        decision = [line.removeprefix('审查结论：') for line in lines if line.startswith('审查结论：')]
        _, passed, others = REVIEW[stage]
        if version != [f'受审快照：{draft}'] or len(decision) != 1 or decision[0] not in {passed, *others}:
            raise ValueError(f'缺少匹配的 A5 审查记录或结论无效：{path.name}')
        return decision[0], digest([draft, file_hash(path)])

    def approvable(self, target):
        draft = self.draft(target)
        stage, _ = stage_and_chapter(target)
        if stage not in REVIEW:
            return draft
        decision, snapshot = self.review(target, draft)
        if decision != REVIEW[stage][1]:
            raise ValueError(f'{target} 审查结论为「{decision}」，待处理后复审')
        return snapshot

    def submit(self, target):
        stage, chapter = stage_and_chapter(target)
        path = self.path(target)
        if stage == 'strategy' and not self.state['chapters']:
            raise ValueError('请先登记全篇规划中的章节顺序')
        task = self.next_task()
        if (task['action'], task.get('target')) != ('submit', target):
            raise ValueError(f'当前步骤：{task["action"]} {task.get("target", "")}'.rstrip())
        context = self.context(target)
        snapshot = digest([target, context, file_hash(path)])
        if snapshot == self.state['drafts'].get(target):
            raise ValueError('成果内容与上次提交相同，请先完成修订')
        self.state['drafts'][target] = snapshot
        self.state['contexts'][target] = context
        if 'batch' in self.state:
            self.state['batch']['repairs'].pop(target, None)
        if stage == 'outline' and chapter in self.state['revisions']:
            self.state['revisions'][chapter]['new_outline'] = snapshot
        return snapshot

    def next_task(self):
        for target in ('intake', 'requirements', 'strategy'):
            try:
                snapshot = self.draft(target)
            except ValueError as error:
                return self.task('submit', target, reason=str(error))
            if self.state['approved'].get(target) != snapshot:
                return self.task('approve', target, snapshot=snapshot)
        if 'batch' in self.state:
            pending = self.batch_task()
            if pending:
                return pending
        else:
            for chapter in self.state['chapters']:
                pending = self.chapter_task(chapter)
                if pending:
                    return pending
        return {'action': 'handoff', 'agent': 'A0', 'skills': ['bid-workflow-coordination'],
                'reason': '各章已放行，可交接合稿与交付核验'}

    def batch_task(self):
        # Create the complete outline set before sending the first chapter to A5.
        for chapter in self.state['chapters']:
            target = f'outline-{chapter}'
            path = self.path(target)
            if not path.is_file() or not path.read_bytes().strip():
                if target in self.state['drafts']:
                    return self.task('restore', target, reason='已提交的纲要缺失，请恢复后继续')
                return self.task('prepare', target)
        for stage in ('outline', 'body'):
            for chapter in self.state['chapters']:
                pending = self.batch_chapter_task(f'{stage}-{chapter}')
                if pending:
                    return pending
        return None

    def batch_chapter_task(self, target):
        context = self.context(target)
        stage, _ = stage_and_chapter(target)
        registered = self.state['drafts'].get(target)
        repair = self.state['batch']['repairs'].get(target)
        if repair and repair['context'] == context and repair['draft'] == registered:
            try:
                _, snapshot = self.review(target, registered)
                if snapshot != repair['snapshot']:
                    raise ValueError('返修依据已变更，请恢复登记时的审查报告')
            except ValueError as error:
                return self.task('restore', target, reason=str(error), restore_review=True)
            return self.task('submit', target, reason='依据已登记的 A5 问题单定点返修',
                             revision=repair)
        try:
            draft = self.draft(target)
        except ValueError as error:
            if stage == 'body' and self.state['contexts'].get(target) == context:
                return self.task('restore', target, reason='请恢复已提交的正文版本，再处理审查结论')
            return self.task('submit', target, reason=str(error))
        try:
            decision, snapshot = self.review(target, draft)
        except ValueError as error:
            return self.task('review', target, snapshot=draft, reason=str(error))
        if decision in ('部分待核', '待补证'):
            return self.task('resolve', target, snapshot=snapshot, reason=decision)
        if decision in ('修订后复审', '退修后复核'):
            return self.task('batch-revise', target, snapshot=snapshot, reason=decision)
        if not self.accepted(target, snapshot):
            return self.task('batch-pass', target, snapshot=snapshot, reason=decision)
        return None

    def start_batch(self):
        if 'batch' in self.state:
            return
        strategy = self.approvable('strategy')
        if self.state['approved'].get('strategy') != strategy:
            raise ValueError('请先确认当前响应策略')
        if self.state['revisions']:
            raise ValueError('请先完成已登记的人工退修轮次，再切换批处理')
        self.state['batch'] = {'passed': {}, 'repairs': {}}
        self.state['events'].append({'action': 'start-batch', 'snapshot': strategy})

    def advance_batch(self, target, version, chapter_local):
        task = self.next_task()
        action = task['action']
        if action not in ('batch-pass', 'batch-revise') or (task['target'], task['snapshot']) != (target, version):
            raise ValueError('当前批处理目标或快照已变更，请重新检查状态')
        record = {'action': action, 'target': target, 'snapshot': version}
        if action == 'batch-pass':
            if chapter_local:
                raise ValueError('章内返修参数只适用于 A5 退修结论')
            self.state['batch']['passed'][target] = version
        else:
            report = self.review_path(target).read_text(encoding='utf-8')
            if not chapter_local or not all(label in report for label in ('修改要求', '关闭条件')):
                raise ValueError('先核实 A5 报告的修改要求、关闭条件及章内返修范围')
            scope = re.findall(r'^\s*返修范围：([^\n]+)$', report, flags=re.M)
            if scope and scope != ['本章']:
                raise ValueError('A5 指出返修超出本章，请处理上游策略或章纲')
            self.state['batch']['repairs'][target] = {
                'draft': self.state['drafts'][target],
                'context': self.context(target),
                'snapshot': version,
            }
        self.state['events'].append(record)

    def chapter_task(self, chapter):
        revision = self.state['revisions'].get(chapter)
        body_target = f'body-{chapter}'
        if not revision and body_target in self.state['drafts']:
            try:
                decision, snapshot = self.review(body_target, self.state['drafts'][body_target])
            except ValueError:
                pass
            else:
                if decision == '退修后复核':
                    return self.task('revise', body_target, snapshot=snapshot, reason=decision)
        for stage in ('outline', 'body'):
            target = f'{stage}-{chapter}'
            try:
                draft = self.draft(target)
            except ValueError as error:
                if stage == 'body' and self.state['contexts'].get(target) == self.context(target):
                    return self.task('restore', target, reason='请恢复已提交的正文版本，再处理其审查结论')
                return self.task('submit', target, reason=str(error))
            if stage == 'outline' and revision and draft != revision.get('new_outline'):
                return self.task('submit', target, reason=revision['direction'])
            try:
                decision, snapshot = self.review(target, draft)
            except ValueError as error:
                return self.task('review', target, snapshot=draft, reason=str(error))
            if decision in ('部分待核', '待补证'):
                return self.task('resolve', target, snapshot=draft, reason=decision)
            if decision == '修订后复审':
                return self.task('submit', target, reason=decision)
            if decision == '退修后复核':
                return self.task('revise', target, snapshot=snapshot, reason=decision)
            if self.state['approved'].get(target) != snapshot:
                return self.task('approve', target, snapshot=snapshot)
        return None

    def task(self, action, target, **details):
        stage, chapter = stage_and_chapter(target)
        if action in ('submit', 'prepare'):
            agent, skills = ROLES[stage]
        elif action == 'review':
            agent, skills = 'A5', [REVIEW[stage][0]]
            if stage == 'body':
                skills.append('technical-bid-writing-style')
        else:
            agent, skills = 'A0', ['bid-workflow-coordination']
        result = {'action': action, 'target': target, 'agent': agent, 'skills': skills,
                  'file': str(self.path(target).relative_to(self.root)), **details}
        if chapter:
            result['chapter'] = chapter
            result['review_file'] = str(self.review_path(target).relative_to(self.root))
        return result

    def confirm(self, action, target, version, direction):
        task = self.next_task()
        if (task['action'], task.get('target'), task.get('snapshot')) != (action, target, version):
            raise ValueError('当前流程目标或快照已变更，请重新检查状态')
        if action == 'approve':
            self.state['approved'][target] = version
            stage, chapter = stage_and_chapter(target)
            if stage == 'body':
                self.state['revisions'].pop(chapter, None)
        else:
            if not direction or not direction.strip():
                raise ValueError('请登记用户确认的返修方向')
            _, chapter = stage_and_chapter(target)
            self.state['revisions'][chapter] = {'direction': direction, 'snapshot': version}


def run(root, args):
    root = root.resolve()
    if args.command == 'init':
        under(root, STATE)
        initialize(root)
    database = under(root, STATE)
    if args.command != 'init' and not database.is_file():
        raise ValueError('项目尚未初始化，请先执行 init')
    connection = sqlite3.connect(database, isolation_level=None)
    try:
        with connection:
            connection.execute('BEGIN IMMEDIATE')
            connection.execute('CREATE TABLE IF NOT EXISTS workflow (id INTEGER PRIMARY KEY, data TEXT)')
            row = connection.execute('SELECT data FROM workflow WHERE id = 1').fetchone()
            if not row and args.command != 'init':
                raise ValueError('缺少工作流状态记录')
            state = json.loads(row[0]) if row else {
                'chapters': [], 'drafts': {}, 'contexts': {}, 'approved': {}, 'revisions': {}, 'events': [],
            }
            flow = Workflow(root, state)
            command = args.command
            if command == 'status':
                status = {'next': flow.next_task(), 'chapters': state['chapters'],
                          'registered_approvals': state['approved'], 'history': state['events']}
                if 'batch' in state:
                    status['batch_passes'] = state['batch']['passed']
                return status
            if command == 'chapters':
                if not all(re.fullmatch(r'[0-9]+', v) for v in args.ids) or len(set(args.ids)) != len(args.ids):
                    raise ValueError('章号须为不重复的数字标识')
                if state['chapters'] != args.ids:
                    state['chapters'] = args.ids
                    state['events'].append({'action': command, 'chapters': args.ids})
            elif command == 'submit':
                snapshot = flow.submit(args.target)
                state['events'].append({'action': command, 'target': args.target, 'snapshot': snapshot})
            elif command == 'start-batch':
                flow.start_batch()
            elif command == 'advance-batch':
                flow.advance_batch(args.target, args.version, args.chapter_local)
            elif command in ('approve', 'revise'):
                direction = getattr(args, 'direction', None)
                flow.confirm(command, args.target, args.version, direction)
                event = {'action': command, 'target': args.target, 'snapshot': args.version}
                if direction:
                    event['direction'] = direction
                state['events'].append(event)
            connection.execute('INSERT OR REPLACE INTO workflow VALUES (1, ?)', (json.dumps(state, ensure_ascii=False),))
            return flow.next_task()
    finally:
        connection.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('project', type=Path)
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('init')
    commands.add_parser('status')
    commands.add_parser('chapters').add_argument('ids', nargs='+')
    commands.add_parser('submit').add_argument('target')
    commands.add_parser('start-batch')
    advance = commands.add_parser('advance-batch')
    advance.add_argument('target')
    advance.add_argument('--version', required=True)
    advance.add_argument('--chapter-local', action='store_true')
    for name in ('approve', 'revise'):
        command = commands.add_parser(name)
        command.add_argument('target')
        command.add_argument('--version', required=True)
        if name == 'revise':
            command.add_argument('--direction', required=True)
    args = parser.parse_args()
    try:
        print(json.dumps(run(args.project, args), indent=2, ensure_ascii=False))
    except (OSError, ValueError, sqlite3.Error) as error:
        parser.exit(1, f'阻塞：{error}\n')


if __name__ == '__main__':
    main()
