# SPDX-License-Identifier: GPL-2.0-only
"""BISECT_LOG parsing and the step journal.

The journal is a chain of git commits (first parents), one root commit
holding the session meta data and one commit per answered step.  Each
step commit has the tested revision as an extra parent, which keeps it
from being pruned.
"""
import json
import re
import time

from . import gitx

JOURNAL_REF = 'refs/worktree/bst/journal'
REDO_REF = 'refs/worktree/bst/redo'

SHA = r'([0-9a-f]{40}|[0-9a-f]{64})'
ANS_RE = re.compile(r'^git bisect (\S+) ' + SHA + '$')
DROP_RE = re.compile(r'^# (status:|first |possible first )')
INIT_RE = re.compile(r'^# (\S+): \[' + SHA + r'\]')
NOTE = '# note:'


def role_of(term, new, old):
    return 'new' if term == new else 'old' if term == old else 'skip'


def label_of(mode, role):
    """Answer to "does the bug reproduce?" for a role."""
    if role == 'skip':
        return 'skip'
    return 'yes' if (role == 'new') == (mode != 'fix') else 'no'


class Step:
    def __init__(self, term, role, rev, cmd, note='', files=None, info=None):
        self.term, self.role, self.rev, self.cmd = term, role, rev, cmd
        self.note = note
        self.files = files or {}    # tree path -> blob sha
        self.info = info or {}
        self.commit = self.parent = None

    def log_lines(self):
        return self.cmd + [(NOTE + ' ' + l).rstrip()
                           for l in self.note.splitlines()]


def parse_log(text, new, old):
    """Split BISECT_LOG into (preamble, answer steps, trailing lines).

    Lines git regenerates (status, first bad commit) are dropped, except
    in the tail, which is kept so that it can be written back.
    """
    pre, steps, buf, tail = [], [], [], []
    started = False
    for line in text.splitlines():
        if not started:
            pre.append(line)
            started = line.startswith('git bisect start')
            continue
        m = ANS_RE.match(line)
        if m and m.group(1) in (new, old, 'skip'):
            steps.append(Step(m.group(1), role_of(m.group(1), new, old),
                              m.group(2), buf + [line]))
            buf, tail = [], []
        elif line.startswith(NOTE) and steps and not buf:
            n = line[len(NOTE):]
            n = n[1:] if n.startswith(' ') else n
            steps[-1].note += ('\n' if steps[-1].note else '') + n
        else:
            tail.append(line)
            if not DROP_RE.match(line):
                buf.append(line)
    return pre, steps, tail


class Journal:
    def __init__(self, meta, pre, steps=None, applied=None):
        self.meta, self.pre = meta, pre
        self.steps = steps or []
        self.applied = len(self.steps) if applied is None else applied
        self.root = None
        self.dirty = False

    def set_meta(self, **kw):
        self.meta.update(kw)
        self.root = None            # forces the whole chain to be rewritten
        self.dirty = True

    def commits(self):
        return [self.root] + [s.commit for s in self.steps]

    def tip(self):
        return self.commits()[self.applied]

    def write(self, tmpdir=None):
        tmpdir = tmpdir or gitx.gitdir()
        if self.root is None:
            blobs = {'meta.json': gitx.hash_data(
                         json.dumps(self.meta, indent=1).encode()),
                     'log': gitx.hash_data(('\n'.join(self.pre) + '\n').encode())}
            self.root = gitx.commit_tree(gitx.write_tree(blobs, tmpdir),
                                         [], 'bst: start')
        # the initial revs ride along with the first step against pruning
        seeds = []
        for l in self.pre:
            m = INIT_RE.match(l)
            if m and m.group(2) not in seeds:
                seeds.append(m.group(2))
        prev = self.root
        for n, s in enumerate(self.steps, 1):
            if s.commit and s.parent == prev:
                prev = s.commit
                continue
            sj = {'term': s.term, 'role': s.role, 'rev': s.rev, 'info': s.info}
            ents = dict(s.files)
            ents['step.json'] = gitx.hash_data(json.dumps(sj, indent=1).encode())
            ents['log'] = gitx.hash_data(('\n'.join(s.cmd) + '\n').encode())
            if s.note:
                ents['note'] = gitx.hash_data(s.note.encode())
            parents = [prev]
            for p in ([s.rev] + (seeds if n == 1 else [])):
                if p not in parents:
                    parents.append(p)
            s.commit = gitx.commit_tree(
                gitx.write_tree(ents, tmpdir), parents,
                'bst: step %d %s %s' % (n, s.term, s.rev[:12]))
            s.parent = prev
            prev = s.commit
        cs = self.commits()
        gitx.update_refs({
            JOURNAL_REF: cs[self.applied],
            REDO_REF: cs[-1] if self.applied < len(self.steps) else None})
        self.dirty = False


def load_journal(tip=None, full=None):
    """Load the live journal, or the one ending at commit `tip`."""
    if tip is None:
        tip, full = gitx.ref_value(JOURNAL_REF), gitx.ref_value(REDO_REF)
    if not tip:
        return None
    chain = gitx.out('rev-list', '--first-parent', '--reverse',
                     full or tip).split()
    applied = int(gitx.out('rev-list', '--first-parent', '--count', tip)) - 1
    if chain[applied:applied + 1] != [tip]:
        chain, applied = gitx.out('rev-list', '--first-parent', '--reverse',
                                  tip).split(), len(chain) - 1
    cat = gitx.Cat()
    try:
        f = gitx.tree_files(chain[0])
        j = Journal(json.loads(cat.get(f['meta.json'])),
                    cat.get(f['log']).decode().splitlines())
        j.root = prev = chain[0]
        for c in chain[1:]:
            f = gitx.tree_files(c)
            sj = json.loads(cat.get(f.pop('step.json')))
            cmd = cat.get(f.pop('log')).decode().splitlines()
            note = cat.get(f.pop('note')).decode() if 'note' in f else ''
            s = Step(sj['term'], sj['role'], sj['rev'], cmd, note, f,
                     sj.get('info'))
            s.commit, s.parent, prev = c, prev, c
            j.steps.append(s)
    finally:
        cat.close()
    j.applied = applied
    return j


def now():
    return time.time()


def fmt_time(ts):
    return time.strftime('%F %T', time.localtime(ts)) if ts else '-'
