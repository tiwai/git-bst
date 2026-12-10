# SPDX-License-Identifier: GPL-2.0-only
"""End-to-end tests: drive git-bst on synthetic repositories.

Run: python3 -m unittest discover -s t
"""
import os
import subprocess
import sys
import tempfile
import unittest

BST = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'git-bst')


class Repo:
    """Linear history c1..c20; the file `bug` marks "bug present"."""

    def __init__(self, kind):
        self.dir = tempfile.mkdtemp(prefix='bst-test-')
        self.env = dict(os.environ, LANGUAGE='C', GIT_EDITOR='true',
                        GIT_CONFIG_GLOBAL='/dev/null',
                        GIT_CONFIG_SYSTEM='/dev/null',
                        GIT_AUTHOR_NAME='t', GIT_AUTHOR_EMAIL='t@e',
                        GIT_COMMITTER_NAME='t', GIT_COMMITTER_EMAIL='t@e')
        self.git('init', '-q', '-b', 'main')
        self.c = {}
        for i in range(1, 21):
            bug = os.path.join(self.dir, 'bug')
            if kind == 'regression' and i == 10:
                open(bug, 'w').close()
            if kind == 'fix':
                if i == 1:
                    open(bug, 'w').close()
                if i == 15:
                    os.unlink(bug)
            with open(os.path.join(self.dir, 'f'), 'w') as f:
                f.write('%d\n' % i)
            self.git('add', '-A')
            self.git('commit', '-q', '-m', 'c%d' % i)
            self.c[i] = self.git('rev-parse', 'HEAD').strip()
        self.culprit = self.c[10 if kind == 'regression' else 15]

    def git(self, *a, check=True):
        p = subprocess.run(('git',) + a, cwd=self.dir, env=self.env,
                           capture_output=True, text=True)
        if check and p.returncode:
            raise AssertionError('git %s: %s' % (a, p.stderr))
        return p.stdout

    def bst(self, *a, check=True):
        p = subprocess.run((sys.executable, BST) + a, cwd=self.dir,
                           env=self.env, capture_output=True, text=True)
        if check and p.returncode:
            raise AssertionError('bst %s: %s%s' % (a, p.stdout, p.stderr))
        return p

    def has_bug(self):
        return os.path.exists(os.path.join(self.dir, 'bug'))

    def head(self):
        return self.git('rev-parse', 'HEAD').strip()

    def answer_until_done(self, **kw):
        for _ in range(20):
            p = self.bst('yes' if self.has_bug() else 'no', **kw)
            if 'is the first' in p.stdout:
                return p
        raise AssertionError('no culprit found')

    def reflog_len(self):
        return len(self.git('reflog', 'show', 'HEAD').splitlines())


class T(unittest.TestCase):
    def setUp(self):
        self.r = Repo('regression')

    def test_version(self):
        self.assertRegex(self.r.bst('--version').stdout, r'^git-bst \d+\.\d+')

    def test_regression(self):
        r = self.r
        r.bst('start', r.c[20], r.c[1])
        p = r.answer_until_done()
        self.assertIn(r.culprit, p.stdout)

    def test_fix_mode(self):
        r = Repo('fix')
        r.bst('start', '--fix', r.c[20], r.c[1])
        self.assertIn('find-fix', r.bst('status').stdout)
        p = r.answer_until_done()
        self.assertIn(r.culprit, p.stdout)
        self.assertRegex(p.stdout, r"is the first '?fixed'? commit")

    def test_undo_redo(self):
        r = self.r
        r.bst('start', r.c[20], r.c[1])
        h0 = r.head()
        r.bst('yes' if r.has_bug() else 'no')
        h1 = r.head()
        r.bst('yes')                    # wrong answer on purpose
        n = r.reflog_len()
        r.bst('undo')
        self.assertEqual(r.head(), h1)
        self.assertEqual(r.reflog_len(), n + 1)     # exactly one checkout
        r.bst('redo')
        self.assertNotEqual(r.head(), h1)
        r.bst('undo', '2')
        self.assertEqual(r.head(), h0)
        self.assertEqual(r.bst('undo', check=False).returncode, 1)
        # same state as plain git: log replays
        r.bst('redo', '2')
        log = r.git('bisect', 'log')
        self.assertEqual(log.count('git bisect'), 3)

    def test_undo_matches_plain_git(self):
        r = self.r
        r.bst('start', r.c[20], r.c[1])
        r.bst('yes' if r.has_bug() else 'no')
        refs = r.git('for-each-ref', 'refs/bisect')
        log = r.git('bisect', 'log')
        r.bst('yes' if r.has_bug() else 'no')
        r.bst('undo')
        self.assertEqual(r.git('for-each-ref', 'refs/bisect'), refs)
        self.assertEqual(r.git('bisect', 'log'), log)

    def test_new_answer_drops_redo(self):
        r = self.r
        r.bst('start', r.c[20], r.c[1])
        r.bst('yes' if r.has_bug() else 'no')
        r.bst('yes' if r.has_bug() else 'no')
        r.bst('undo')
        r.bst('yes' if r.has_bug() else 'no')
        self.assertEqual(r.bst('redo', check=False).returncode, 1)

    def test_pick_refuses_answered_or_outside(self):
        r = self.r
        r.bst('start', r.c[20], r.c[1])
        done = r.head()
        r.bst('yes' if r.has_bug() else 'no')
        for c in (done, r.c[20], r.c[1]):
            p = r.bst('pick', c, check=False)
            self.assertEqual(p.returncode, 1, p.stdout + p.stderr)

    def test_wrong_answer_amend(self):
        r = self.r
        r.bst('start', r.c[20], r.c[1])
        r.bst('no' if r.has_bug() else 'yes')       # wrong
        for _ in range(3):
            r.bst('yes' if r.has_bug() else 'no')
        r.bst('amend', '1', 'yes' if r.has_bug() else 'no')
        # correct facts only now: the final answer must be the culprit
        for _ in range(6):
            if r.bst('status').stdout.count('finished'):
                break
            r.bst('yes' if r.has_bug() else 'no')
        self.assertIn(r.culprit, r.git('bisect', 'log'))

    def test_start_bare_then_checkout(self):
        r = self.r
        r.git('config', 'bst.artifact', '.config')
        cfg = os.path.join(r.dir, '.config')
        with open(cfg, 'w') as f:
            f.write('HEAD\n')
        r.bst('start')
        r.bst('yes')
        r.git('checkout', '-q', r.c[2])
        with open(cfg, 'w') as f:
            f.write('OLD\n')
        r.bst('no')
        self.assertEqual(r.bst('artifact', 'cat', '1', '.config').stdout,
                         'HEAD\n')
        self.assertEqual(r.bst('artifact', 'cat', '2', '.config').stdout,
                         'OLD\n')
        # undoing back to "bad only" must not start bisecting by itself
        mid = r.head()
        r.bst('undo')
        self.assertEqual(r.head(), mid)
        # answering another commit by name saves no files
        r.bst('no', r.c[1])
        self.assertNotIn('artifacts/', r.bst('show', '2').stdout)

    def test_artifact_add_edit_rm(self):
        r = self.r
        r.bst('start', r.c[20], r.c[1])
        r.bst('yes' if r.has_bug() else 'no')
        extra = os.path.join(r.dir, 'dmesg.txt')
        with open(extra, 'w') as f:
            f.write('oops\n')
        r.bst('artifact', 'add', '1', 'dmesg.txt')
        self.assertEqual(r.bst('artifact', 'cat', '1', 'dmesg.txt').stdout,
                         'oops\n')
        ed = os.path.join(r.dir, 'ed.sh')
        with open(ed, 'w') as f:
            f.write('#!/bin/sh\necho more >> "$1"\n')
        os.chmod(ed, 0o755)
        r.env['GIT_EDITOR'] = ed
        r.bst('artifact', 'edit', '1', 'dmesg.txt')
        self.assertEqual(r.bst('artifact', 'cat', '1', 'dmesg.txt').stdout,
                         'oops\nmore\n')
        r.bst('yes' if r.has_bug() else 'no')   # later steps survive edits
        r.bst('artifact', 'rm', '1', 'dmesg.txt')
        self.assertNotIn('dmesg', r.bst('show', '1').stdout)
        self.assertEqual(len(r.bst('log').stdout.splitlines()), 3)
        r.bst('artifact', 'rm', '1', 'dmesg.txt', check=False)

    def test_notes_and_artifacts(self):
        r = self.r
        r.git('config', 'bst.artifact', '.config')
        r.git('config', 'bst.capture.kver', 'echo built-$BST_X')
        cfg = os.path.join(r.dir, '.config')
        r.bst('start', '--desc', 'sound bug', r.c[20], r.c[1])
        with open(cfg, 'w') as f:
            f.write('CONFIG_A=y\n')
        r.bst('yes' if r.has_bug() else 'no', '-m', 'first\nsecond line')
        with open(cfg, 'w') as f:
            f.write('CONFIG_A=n\n')
        r.bst('yes' if r.has_bug() else 'no')
        self.assertIn('first', r.bst('log').stdout)
        self.assertIn('artifacts/.config', r.bst('show', '1').stdout)
        self.assertEqual(r.bst('artifact', 'cat', '1', '.config').stdout,
                         'CONFIG_A=y\n')
        d = r.bst('artifact', 'diff', '1', '2').stdout
        self.assertIn('-CONFIG_A=y', d)
        self.assertIn('+CONFIG_A=n', d)
        r.bst('artifact', 'restore', '1', '.config')
        with open(cfg) as f:
            self.assertEqual(f.read(), 'CONFIG_A=y\n')
        # notes are comments in the bisect log; replay still works
        log = r.git('bisect', 'log')
        self.assertIn('# note: first', log)
        with open(os.path.join(r.dir, 'saved.log'), 'w') as f:
            f.write(log)
        r.git('bisect', 'reset')
        r.git('bisect', 'replay', 'saved.log')
        # undo/redo keep the artifacts
        r.bst('undo')
        r.bst('redo')
        self.assertIn('CONFIG_A=n', r.bst('artifact', 'cat', '2', '.config').stdout)
        r.bst('note', '2', '-m', 'later note')
        self.assertIn('later note', r.bst('show', '2').stdout)

    def test_undo_restore_artifacts(self):
        r = self.r
        cfg = os.path.join(r.dir, '.config')
        r.git('config', 'bst.artifact', '.config')
        r.bst('start', r.c[20], r.c[1])
        for text in ('A', 'B'):
            with open(cfg, 'w') as f:
                f.write(text)
            r.bst('yes' if r.has_bug() else 'no')
        with open(cfg, 'w') as f:
            f.write('C')
        r.bst('undo', '--keep')             # files are left alone
        with open(cfg) as f:
            self.assertEqual(f.read(), 'C')
        r.bst('redo')
        r.bst('undo')                       # default: config used for this commit
        with open(cfg) as f:
            self.assertEqual(f.read(), 'B')

    def test_undo_keeps_ancestors_check(self):
        # A bad answer on a side branch makes the good rev a non-ancestor of
        # the new bad one; git only checked this once, at the start.
        r = Repo('none')
        r.git('checkout', '-q', '-b', 'side', r.c[3])
        for n in ('s1', 's2'):
            with open(os.path.join(r.dir, 'bug'), 'w') as f:
                f.write(n)
            r.git('add', '-A')
            r.git('commit', '-qm', n)
        r.git('checkout', '-q', 'main')
        r.git('merge', '-q', '--no-ff', '-m', 'merge', 'side')
        r.bst('start', 'HEAD', r.c[5])
        n = 0
        while True:
            p = r.bst('yes' if r.has_bug() else 'no')
            n += 1
            if 'is the first' in p.stdout:
                break
        rev = r.git('bisect', 'log').split('git bisect ')[-1].split()[1]
        p = r.bst('undo')
        self.assertNotIn('merge base', p.stdout)
        self.assertEqual(r.head(), rev)         # the commit tested at that step
        r.bst('redo')
        r.bst('undo')
        head = r.head()
        r.bst('save')
        self.assertNotIn('merge base', r.bst('restore', 's1').stdout)
        self.assertEqual(r.head(), head)
        for _ in range(n - 1):
            self.assertNotIn('merge base', r.bst('undo').stdout)

    def test_opposite_answer_refused(self):
        r = self.r
        r.bst('start', r.c[20], r.c[1])
        h = r.head()
        r.bst('no')
        p = r.bst('yes', h, check=False)
        self.assertEqual(p.returncode, 1)
        self.assertIn('already answered "no" at step 1', p.stderr)
        self.assertIn('amend 1 yes', p.stderr)
        self.assertEqual(r.bst('log').stdout.count('\n'), 2)   # nothing added
        r.bst('yes', h, '--force')
        self.assertEqual(r.bst('log').stdout.count('\n'), 3)

    def test_undo_then_other_answer(self):
        r = self.r
        r.bst('start', r.c[20], r.c[1])
        r.bst('no')                     # wrong, whatever the commit has
        r.bst('undo')
        r.bst('yes')                    # the standard way to correct it
        self.assertEqual(r.bst('log').stdout.count('\n'), 2)

    def test_skip_then_answer_allowed(self):
        r = self.r
        r.bst('start', r.c[20], r.c[1])
        h = r.head()
        r.bst('skip')
        r.bst('yes', h)

    def test_skip_last_testable(self):
        r = self.r
        r.bst('start', r.c[4], r.c[1])
        n = r.bst('log').stdout.count('\n')
        r.bst('skip')                       # another is left
        p = r.bst('skip', check=False)      # the last one: refused
        self.assertNotEqual(p.returncode, 0)
        self.assertEqual(r.bst('log').stdout.count('\n'), n + 1)

    def test_no_repeat_when_exhausted(self):
        r = self.r
        r.bst('start', r.c[4], r.c[1])
        r.bst('skip')
        r.bst('skip', '--force')
        n = r.bst('log').stdout.count('\n')
        for w in ('skip', 'yes', 'no'):
            self.assertNotEqual(r.bst(w, check=False).returncode, 0)
        self.assertEqual(r.bst('log').stdout.count('\n'), n)

    def test_force_keeps_answer_when_exhausted(self):
        r = self.r
        r.bst('start', r.c[4], r.c[1])
        r.bst('skip')
        r.bst('skip', '--force')
        r.bst('yes', '--force', check=False)
        n = r.bst('log').stdout.count('\n')
        for w in ('yes', 'no'):
            self.assertNotEqual(
                r.bst(w, '--force', check=False).returncode, 0)
        self.assertEqual(r.bst('log').stdout.count('\n'), n)

    def test_no_answer_when_finished_after_restore(self):
        r = self.r
        r.bst('start', r.c[2], r.c[1])      # finishes right away
        r.bst('save', 'fin')
        r.bst('reset')
        r.bst('restore', 'fin')
        n = r.bst('log').stdout.count('\n')
        for w in ('yes', 'no', 'skip'):
            for f in ((), ('--force',)):
                self.assertNotEqual(
                    r.bst(w, *f, check=False).returncode, 0)
        self.assertEqual(r.bst('log').stdout.count('\n'), n)

    def test_save_restore(self):
        r = self.r
        r.bst('start', '--desc', 'x', r.c[20], r.c[1])
        r.bst('yes' if r.has_bug() else 'no', '-m', 'keepme')
        r.bst('yes' if r.has_bug() else 'no')
        head = r.head()
        r.bst('save', 'one')
        self.assertEqual(r.git('rev-parse', '--abbrev-ref', 'HEAD').strip(), 'main')
        self.assertFalse(os.path.exists(os.path.join(r.dir, '.git', 'BISECT_LOG')))
        r.git('gc', '-q', '--prune=now')
        self.assertIn('one', r.bst('list').stdout)
        r.bst('restore', 'one')
        self.assertEqual(r.head(), head)
        self.assertIn('keepme', r.bst('log').stdout)
        r.answer_until_done()

    def test_save_bad_name(self):
        r = self.r
        r.bst('start', r.c[20], r.c[1])
        for n in ('a b', 'x/y', 'a..b', 'a.lock', 'a:b'):
            p = r.bst('save', n, check=False)
            self.assertNotEqual(p.returncode, 0, n)
            self.assertIn('invalid session name', p.stderr)
        r.bst('save', 'ok-1.2')

    def test_save_restore_no_revs(self):
        r = self.r
        r.bst('start')                  # BISECT_TERMS appears later
        r.bst('yes', r.c[20])
        r.bst('no', r.c[1])
        head = r.head()
        r.bst('save')
        r.bst('restore', 's1')
        self.assertEqual(r.head(), head)

    def test_restore_old_save_without_terms(self):
        r = self.r
        r.bst('start')
        r.bst('yes', r.c[20])
        r.bst('no', r.c[1])
        head = r.head()
        r.bst('save')
        # rewrite s1 the way older versions stored it: no BISECT_TERMS
        sys.path.insert(0, os.path.join(os.path.dirname(BST)))
        from bst import gitx
        from bst.model import load_journal
        cwd = os.getcwd()
        os.chdir(r.dir)
        try:
            j = load_journal(gitx.ref_value('refs/bst/sessions/s1'))
            files = dict(j.meta['files'])
            files.pop('BISECT_TERMS')
            j.set_meta(files=files)
            j.write(r.dir + '/.git')
            gitx.update_refs({'refs/bst/sessions/s1': j.tip()})
        finally:
            os.chdir(cwd)
        r.bst('restore', 's1')
        self.assertEqual(r.head(), head)

    def test_stack(self):
        r = self.r
        r.bst('start', r.c[20], r.c[1])
        r.bst('yes' if r.has_bug() else 'no')
        head = r.head()
        r.bst('push', '--desc', 'nested', r.c[12], r.c[3])
        self.assertIn('nested', r.bst('status').stdout)
        r.answer_until_done()
        r.bst('pop')
        self.assertEqual(r.head(), head)
        self.assertEqual(r.bst('log').stdout.count('\n'), 2)
        r.bst('reset')
        self.assertEqual(r.git('rev-parse', '--abbrev-ref', 'HEAD').strip(), 'main')

    def test_run(self):
        r = self.r
        with open(os.path.join(r.dir, '..', 'bst-t.sh'), 'w') as f:
            f.write('#!/bin/sh\ntest ! -e bug\n')
        script = os.path.abspath(os.path.join(r.dir, '..', 'bst-t.sh'))
        os.chmod(script, 0o755)
        r.bst('start', r.c[20], r.c[1])
        p = r.bst('run', '--', script)
        self.assertIn(r.culprit, r.git('bisect', 'log'))
        self.assertIn('run.log', r.bst('show', '1').stdout)
        os.unlink(script)

    def test_run_fix(self):
        r = Repo('fix')
        script = os.path.abspath(os.path.join(r.dir, '..', 'bst-t2.sh'))
        with open(script, 'w') as f:
            f.write('#!/bin/sh\ntest ! -e bug\n')     # same script: passes = fixed
        os.chmod(script, 0o755)
        r.bst('start', '--fix', r.c[20], r.c[1])
        r.bst('run', '--', script)
        self.assertIn(r.culprit, r.git('bisect', 'log'))
        os.unlink(script)

    def test_adopt_plain_git(self):
        r = self.r
        r.git('bisect', 'start', r.c[20], r.c[1])
        r.git('bisect', 'bad' if r.has_bug() else 'good')
        self.assertIn('1 answered', r.bst('status').stdout)
        r.bst('yes' if r.has_bug() else 'no', '-m', 'mixed')
        r.git('bisect', 'bad' if r.has_bug() else 'good')
        r.bst('undo')
        log = r.bst('log').stdout
        self.assertIn('mixed', log)
        self.assertIn('x  3', log)              # the plain-git answer is undone
        r.git('bisect', 'reset')
        self.assertIn('No bisect', r.bst('status').stdout)

    def test_set_meta(self):
        r = self.r
        r.bst('start')
        r.bst('set', 'desc', 'later')
        self.assertIn('later', r.bst('status').stdout)
        p = r.bst('set', 'mode', 'fix', check=False)
        self.assertEqual(p.returncode, 1)               # bad/good terms
        self.assertIn('--fix', p.stderr)
        r.bst('reset')
        r.bst('start', '--fix')
        self.assertEqual(r.bst('set', 'mode', 'regression',
                               check=False).returncode, 1)
        r.git('bisect', 'reset')
        r.git('bisect', 'start', '--term-old=old', '--term-new=new')
        r.bst('set', 'mode', 'fix')                     # custom terms: allowed
        self.assertIn('find-fix', r.bst('status').stdout)

    def test_skip_and_terms(self):
        r = self.r
        r.bst('start', r.c[20], r.c[1])
        r.bst('skip')
        r.bst('good' if not r.has_bug() else 'bad')
        r.bst('undo', '2')
        self.assertEqual(r.bst('log').stdout.count('\n'), 3)

    def test_finished_hook(self):
        r = self.r
        out = os.path.join(r.dir, '..', os.path.basename(r.dir) + '.hook')
        r.git('config', 'bst.hook.finished',
              'echo "$BST_EVENT $BST_REV $BST_TERM $BST_STEPS" >> ' + out)
        r.git('config', '--add', 'bst.hook.finished', 'exit 3')
        r.bst('start', r.c[20], r.c[1])
        self.assertFalse(os.path.exists(out))
        p = r.bst('run', 'test', '!', '-e', 'bug')
        self.assertIn('hook finished exited with 3', p.stderr)
        with open(out) as f:
            lines = f.read().splitlines()
        os.unlink(out)
        self.assertEqual(len(lines), 1)
        ev, rev, term, _ = lines[0].split()
        self.assertEqual((ev, rev, term), ('finished', r.culprit, 'bad'))


if __name__ == '__main__':
    unittest.main()
