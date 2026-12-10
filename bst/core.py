# SPDX-License-Identifier: GPL-2.0-only
"""Session engine: keeps git's BISECT_* state and the journal in sync."""
import glob
import os
import re
import signal
import subprocess
import sys
import threading
from collections import deque

from . import effects, gitx
from .i18n import _, ngettext
from .gitx import Error
from .model import (INIT_RE, JOURNAL_REF, REDO_REF, Journal, label_of,
                    load_journal, now, parse_log)

FILES = ('BISECT_START', 'BISECT_TERMS', 'BISECT_NAMES',
         'BISECT_FIRST_PARENT', 'BISECT_RESET_WHEN_FOUND')
SESS = 'refs/bst/sessions/'
NAME_RE = re.compile(r'[A-Za-z0-9_][A-Za-z0-9_.-]*$')


def check_name(name):
    if (not NAME_RE.match(name) or '..' in name
            or name.endswith(('.', '.lock'))):
        raise Error(_("invalid session name '%s': use letters, digits, "
                    "'_', '-' and '.' only (no spaces or slashes, "
                    "not starting with '-' or '.')") % name)
STACK = 'refs/bst/stack/'


def ref_name(term, rev, new, old):
    """The refs/bisect ref git uses for an answer."""
    if term == new:
        return 'refs/bisect/' + new
    return 'refs/bisect/%s-%s' % (term, rev)


def role_for(word, mode, new, old):
    w = word.lower()
    if w in ('yes', 'y'):
        return 'old' if mode == 'fix' else 'new'
    if w in ('no', 'n'):
        return 'new' if mode == 'fix' else 'old'
    if w == 'skip':
        return 'skip'
    if word == new:
        return 'new'
    if word == old:
        return 'old'
    raise Error(_("unknown answer '%s' (use yes, no, skip, '%s' or '%s')")
                % (word, new, old))


class Bst:
    def __init__(self):
        self.gd = gitx.gitdir()
        self.top = gitx.toplevel()
        self.defer = False      # TUI: queue hooks until the screen is free
        self.pending = []
        self.cells = None       # TUI: screen cells for the celebration

    # -- live git state -------------------------------------------------
    def path(self, name):
        return os.path.join(self.gd, name)

    def read(self, name):
        try:
            with open(self.path(name)) as f:
                return f.read()
        except FileNotFoundError:
            return None

    def running(self):
        return bool((self.read('BISECT_START') or '').strip())

    def terms(self):
        t = (self.read('BISECT_TERMS') or '').split()
        return (t[0], t[1]) if len(t) >= 2 else ('bad', 'good')

    def finished(self):
        return any(l.startswith('# first ')
                   for l in (self.read('BISECT_LOG') or '').splitlines())

    def exhausted(self):
        """Only skipped commits are left to test."""
        return any(l.startswith('# possible first ')
                   for l in (self.read('BISECT_LOG') or '').splitlines())

    def current_rev(self):
        return gitx.ref_value('BISECT_HEAD') or gitx.ref_value('HEAD')

    def start_point(self):
        b = gitx.run('symbolic-ref', '-q', '--short', 'HEAD',
                     check=False).stdout.strip()
        return b or gitx.rev_parse('HEAD')

    def range_left(self, j):
        """(revisions, steps) still to test, or None."""
        if self.finished():
            return None
        new, old = j.meta['terms']
        r = gitx.refs('refs/bisect/')
        bad = r.get('refs/bisect/' + new)
        goods = [v for k, v in r.items()
                 if k.startswith('refs/bisect/%s-' % old)]
        if not (bad and goods):
            return None
        p = gitx.run('rev-list', '--bisect-vars', bad, '--not', *goods,
                     check=False)
        v = dict(l.split('=', 1) for l in p.stdout.splitlines() if '=' in l)
        if 'bisect_all' not in v:
            return None
        return v['bisect_all'], v.get('bisect_steps', '?')

    def range_revs(self, j):
        """Commits still in the range (set), or None."""
        if self.finished():
            return None
        new, old = j.meta['terms']
        r = gitx.refs('refs/bisect/')
        bad = r.get('refs/bisect/' + new)
        goods = [v for k, v in r.items()
                 if k.startswith('refs/bisect/%s-' % old)]
        if not (bad and goods):
            return None
        p = gitx.run('rev-list', bad, '--not', *goods, check=False)
        return set(p.stdout.split())

    def drop_journal(self):
        gitx.update_refs({JOURNAL_REF: None, REDO_REF: None})

    # -- journal <-> BISECT_LOG ------------------------------------------
    def ancestors_ok(self):
        return os.path.exists(self.path('BISECT_ANCESTORS_OK'))

    def live_files(self):
        return {n: self.read(n) for n in FILES if self.read(n) is not None}

    def adopt(self, pre, steps, extra=None):
        new, old = self.terms()
        files = self.live_files()
        meta = {'mode': 'fix' if (new, old) == ('fixed', 'broken')
                else 'regression',
                'desc': '', 'run': '', 'artifacts': [], 'terms': [new, old],
                'files': files, 'created': now(),
                'no_checkout': bool(gitx.ref_value('BISECT_HEAD'))}
        meta.update(extra or {})
        for s in steps:
            s.info.update(ts=now(), src='git')
        if steps:
            steps[-1].info['aok'] = self.ancestors_ok()
        else:
            meta['aok'] = self.ancestors_ok()
        j = Journal(meta, pre, steps)
        j.dirty = True
        return j

    def sync(self, write=True, extra=None):
        """Bring the journal in line with BISECT_LOG; None if no session."""
        if not self.running():
            if gitx.ref_value(JOURNAL_REF):
                self.drop_journal()
            return None
        new, old = self.terms()
        pre, steps, __ = parse_log(self.read('BISECT_LOG') or '', new, old)
        j = load_journal()
        if j is None or j.pre != pre:
            j = self.adopt(pre, steps, extra)
        else:
            cur = j.steps[:j.applied]
            p = 0
            while (p < min(len(cur), len(steps)) and
                   cur[p].cmd[-1] == steps[p].cmd[-1]):
                p += 1
            if p != len(cur) or len(steps) != len(cur):
                for s in steps[p:]:
                    s.info.update(ts=now(), src='git')
                if steps[p:]:
                    steps[-1].info['aok'] = self.ancestors_ok()
                j.steps = cur[:p] + steps[p:]
                j.applied = len(j.steps)
                j.dirty = True
        if write and j.dirty:
            j.write(self.gd)
        return j

    def need(self, write=True):
        j = self.sync(write)
        if not j:
            raise Error(_('no bisect session in progress (try: git bst start)'))
        return j

    def write_log(self, j, tail=None):
        if tail is None:
            tail = parse_log(self.read('BISECT_LOG') or '',
                             *j.meta['terms'])[2]
        lines = list(j.pre)
        for s in j.steps[:j.applied]:
            lines += s.log_lines()
        with open(self.path('BISECT_LOG'), 'w') as f:
            f.write(''.join(l + '\n' for l in lines + tail))

    def set_ancestors_ok(self, j):
        """Git checks only once that the good revs are ancestors of the bad
        one (and caches that in BISECT_ANCESTORS_OK); repeating the check
        later can ask for a merge base that the original run never needed.
        Recreate the state of the last applied step.  Unknown: keep as is.
        """
        want = None
        for s in reversed(j.steps[:j.applied]):
            if s.info.get('aok') is not None:
                want = s.info['aok']
                break
        else:
            want = j.meta.get('aok')
        if want is None:
            return
        path = self.path('BISECT_ANCESTORS_OK')
        if want and not os.path.exists(path):
            open(path, 'w').close()
        elif not want and os.path.exists(path):
            os.unlink(path)

    def apply_state(self, j):
        """Make refs/bisect and BISECT_LOG match the applied steps."""
        new, old = j.meta['terms']
        self.write_log(j, tail=[])
        seen = [m.groups() for m in map(INIT_RE.match, j.pre) if m]
        seen += [(s.term, s.rev) for s in j.steps[:j.applied]]
        want = {ref_name(t, r, new, old): r for t, r in seen}
        upd = {r: None for r in gitx.refs('refs/bisect/') if r not in want}
        upd.update(want)
        upd['BISECT_EXPECTED_REV'] = None
        gitx.update_refs(upd)
        self.set_ancestors_ok(j)
        # with only one side known, git would bisect the whole history
        if (any(t == new for t, __ in seen) and
                any(t == old for t, __ in seen)):
            gitx.passthru('bisect', 'next')

    # -- artifacts --------------------------------------------------------
    def tree_path(self, path):
        rel = os.path.relpath(path, self.top)
        if rel.startswith('..'):
            return 'artifacts/_abs/' + os.path.abspath(path).lstrip('/')
        return 'artifacts/' + rel

    def real_path(self, tpath):
        rel = tpath[len('artifacts/'):]
        if rel.startswith('_abs/'):
            return '/' + rel[5:]
        return os.path.join(self.top, rel)

    def fire(self, event, **env):
        """Run the bst.hook.<event> commands (failures only warn)."""
        if self.defer:
            self.pending.append((event, env))
            return
        cmds = gitx.config_all('bst.hook.' + event)
        sys.stdout.flush()
        if event == 'finished' and effects.enabled():
            subj = gitx.out('show', '-s', '--format=%s', env.get('rev') or
                            'HEAD', check=False)
            effects.celebrate(['First %s commit found' % env.get('term', ''),
                               '%.12s %s' % (env.get('rev', ''), subj)],
                              self.cells)
        for cmd in cmds:
            e = dict(os.environ, BST_EVENT=event,
                     **{'BST_' + k.upper(): str(v) for k, v in env.items()})
            rc = subprocess.run(cmd, shell=True, cwd=self.top, env=e).returncode
            if rc:
                print(_('bst: hook %s exited with %d') % (event, rc),
                      file=sys.stderr)

    def run_pending(self, **env):
        """Run the hooks deferred while the TUI owned the terminal."""
        pend, self.pending = self.pending, []
        defer, self.defer = self.defer, False
        try:
            for event, ev in pend:
                self.fire(event, **dict(ev, **env))
        finally:
            self.defer = defer

    def capture(self, j):
        files = {}
        pats = gitx.config_all('bst.artifact') + j.meta.get('artifacts', [])
        for pat in pats:
            full = pat if os.path.isabs(pat) else os.path.join(self.top, pat)
            for path in sorted(glob.glob(full, recursive=True)):
                if os.path.isfile(path):
                    files[self.tree_path(path)] = gitx.hash_file(path)
        for key, cmd in gitx.config_regexp(r'^bst\.capture\.'):
            p = subprocess.run(cmd, shell=True, cwd=self.top,
                               capture_output=True)
            files['artifacts/captures/' + key.split('.', 2)[2]] = \
                gitx.hash_data(p.stdout)
        return files

    # -- operations -------------------------------------------------------
    def start(self, mode='regression', revs=(), paths=(), desc='', run='',
              artifacts=(), first_parent=False, no_checkout=False,
              reset_when_found=None):
        if self.running():
            raise Error(_('a bisect session is in progress '
                        '(see: git bst save / push)'))
        args = ['bisect', 'start']
        if mode == 'fix':
            args += ['--term-old=broken', '--term-new=fixed']
        if first_parent:
            args.append('--first-parent')
        if no_checkout:
            args.append('--no-checkout')
        if reset_when_found is not None:
            args.append('--reset-when-found' +
                        ('=' + reset_when_found if reset_when_found else ''))
        args += list(revs)
        if paths:
            args += ['--'] + list(paths)
        rc = gitx.passthru(*args)
        if rc and not self.running():
            raise Error(_('git bisect start failed'))
        self.sync(extra={'mode': mode, 'desc': desc, 'run': run,
                         'artifacts': list(artifacts)})

    def check_contradiction(self, j, role, rev):
        """Refuse the opposite answer for an already answered commit."""
        if role == 'skip':
            return
        full = self.current_rev()
        if rev:
            full = gitx.run('rev-parse', '-q', '--verify', rev + '^{commit}',
                            check=False).stdout.strip()
        for n, s in enumerate(j.steps[:j.applied], 1):
            if s.rev == full and s.role not in (role, 'skip'):
                was = label_of(j.meta['mode'], s.role)
                raise Error(
                    _('%s was already answered "%s" at step %d.\n'
                    'To correct it: "git bst undo" (if it is the last '
                    'steps) and answer again, or "git bst amend %d %s".\n'
                    'Use --force to answer anyway.') % (
                        full[:12], was, n, n,
                        label_of(j.meta['mode'], role)))

    def check_repeat(self, j, at, force=False):
        """Refuse answers once nothing is left to test.

        When finished, nothing is accepted.  When exhausted, --force
        only overrides an earlier skip; a real yes/no stays.
        """
        if self.finished():
            raise Error(_('the bisection is finished; nothing left to test.\n'
                        'Use "git bst undo" or "git bst amend".'))
        if not self.exhausted():
            return
        prev = [s for s in j.steps[:j.applied] if s.rev == at]
        if prev and not (force and all(s.role == 'skip' for s in prev)):
            raise Error(_('no more commits to test; %s is already answered.\n'
                        'Use "git bst undo" or "git bst amend".')
                        % (at or '')[:12])

    def last_testable(self, j, at):
        """True if skipping `at` would leave nothing but skipped commits."""
        new, old = j.meta['terms']
        r = gitx.refs('refs/bisect/')
        bad = r.get('refs/bisect/' + new)
        goods = [v for k, v in r.items()
                 if k.startswith('refs/bisect/%s-' % old)]
        if not (bad and goods):
            return False
        skips = {v for k, v in r.items() if k.startswith('refs/bisect/skip-')}
        skips.add(at)
        p = gitx.run('rev-list', '--bisect-all', bad, '--not', *goods,
                     check=False)
        revs = {l.split()[0] for l in p.stdout.splitlines() if l.strip()}
        return bool(revs) and not (revs - skips - {bad})

    def answer(self, word, rev=None, note=None, files=None, info=None,
               force=False):
        j = self.need()
        new, old = j.meta['terms']
        role = role_for(word, j.meta['mode'], new, old)
        if not force:
            self.check_contradiction(j, role, rev)
        term = {'new': new, 'old': old, 'skip': 'skip'}[role]
        at = (gitx.rev_parse(rev) if rev else None) or self.current_rev()
        self.check_repeat(j, at, force)
        if role == 'skip' and not force and self.last_testable(j, at):
            raise Error(_('%s is the last commit that can be tested; '
                        'it cannot be skipped.\nAnswer it, or use --force.')
                        % (at or '')[:12])
        got = {}
        full = rev and gitx.run('rev-parse', '-q', '--verify',
                                rev + '^{commit}', check=False).stdout.strip()
        if full and full != self.current_rev():
            print(_('bst: %s is not checked out; saving no files') % full[:12])
        else:
            got = self.capture(j)
        got.update(files or {})
        before = j.applied
        was_done = self.finished()
        rc = gitx.passthru('bisect', term, *([rev] if rev else []))
        j = self.sync(write=False)
        if not j or j.applied <= before:
            raise Error(_('answer not recorded (git bisect exit %d)') % rc)
        s = j.steps[-1]
        s.files.update(got)
        s.info.update(ts=now(), src='bst', aok=self.ancestors_ok(),
                      **(info or {}))
        if note:
            s.note = note
        s.commit = None
        j.write(self.gd)
        self.write_log(j)
        print(_('bst: step %d: %s %s%s%s') % (
            j.applied, label_of(j.meta['mode'], s.role), s.rev[:12],
            ', note' if s.note else '',
            ', %d artifacts' % sum(k.startswith('artifacts/') for k in s.files)
            if any(k.startswith('artifacts/') for k in s.files) else ''))
        if self.finished() and not was_done:
            self.fire('finished', rev=self.found_rev() or '', term=new,
                      mode=j.meta['mode'], steps=j.applied)

    def pick(self, rev):
        """Test `rev` next instead of the suggested commit."""
        j = self.need()
        if self.finished():
            raise Error(_('the bisection is finished'))
        full = gitx.run('rev-parse', '-q', '--verify', rev + '^{commit}',
                        check=False).stdout.strip()
        if not full:
            raise Error(_('not a commit: %s') % rev)
        for n, s in enumerate(j.steps[:j.applied], 1):
            if s.rev == full:
                raise Error(_('%s was already answered at step %d')
                            % (full[:12], n))
        left = self.range_revs(j)
        if left is not None and full not in left:
            raise Error(_('%s is outside the range left to test') % full[:12])
        if j.meta.get('no_checkout'):
            gitx.run('update-ref', 'BISECT_HEAD', full)
        else:
            gitx.run('checkout', '-q', '--detach', full)
        print(_('bst: testing %s next') % full[:12])

    def found_rev(self):
        for l in reversed((self.read('BISECT_LOG') or '').splitlines()):
            m = l.startswith('# first ') and re.search(r'\[([0-9a-f]{40,64})\]', l)
            if m:
                return m.group(1)

    def goto(self, n):
        j = self.need()
        if not 0 <= n <= len(j.steps):
            raise Error(_('no such state: %d answered steps (have %d)')
                        % (n, len(j.steps)))
        j.applied = n
        j.write(self.gd)
        self.apply_state(j)
        return j

    def write_artifact(self, tpath, sha):
        dest = self.real_path(tpath)
        with open(dest, 'wb') as f:
            f.write(gitx.run('cat-file', 'blob', sha, binary=True).stdout)
        return dest

    def put_artifact(self, n, tpath, data=None, src=None):
        """Store data (bytes) or the file `src` as artifact of step n."""
        j = self.need()
        if not 1 <= n <= j.applied:
            raise Error(_('no such step: %d') % n)
        sha = gitx.hash_data(data) if src is None else gitx.hash_file(src)
        j.steps[n - 1].files[tpath] = sha
        j.steps[n - 1].commit = None
        j.write(self.gd)

    def add_artifact(self, n, path):
        if not os.path.isfile(path):
            raise Error(_('not a file: %s') % path)
        self.put_artifact(n, self.tree_path(path), src=path)
        return self.tree_path(path)

    def edit_artifact(self, n, tpath):
        j = self.need()
        if not 1 <= n <= j.applied:
            raise Error(_('no such step: %d') % n)
        sha = j.steps[n - 1].files.get(tpath)
        if not sha:
            raise Error(_("step has no artifact '%s'") % tpath)
        old = gitx.run('cat-file', 'blob', sha, binary=True).stdout
        new = gitx.edit_text(old.decode(errors='replace'),
                             '-' + os.path.basename(tpath))
        if new.encode() == old:
            return False
        self.put_artifact(n, tpath, data=new.encode())
        return True

    def rm_artifact(self, n, tpath):
        j = self.need()
        if not 1 <= n <= j.applied:
            raise Error(_('no such step: %d') % n)
        if tpath not in j.steps[n - 1].files:
            raise Error(_("step has no artifact '%s'") % tpath)
        del j.steps[n - 1].files[tpath]
        j.steps[n - 1].commit = None
        j.write(self.gd)

    def undo(self, count=1, keep=False):
        j = self.need()
        if count > j.applied:
            raise Error(ngettext('only %d step to undo', 'only %d steps to undo',
                                 j.applied) % j.applied)
        j = self.goto(j.applied - count)
        if keep:
            return
        # the commit to test now is normally the one of the first undone step
        s = j.steps[j.applied]
        if s.rev != self.current_rev():
            print(_('bst: not restoring files: the checked-out commit was not '
                  'tested at step %d') % (j.applied + 1))
            return
        for k, sha in sorted(s.files.items()):
            if k.startswith('artifacts/') and \
                    not k.startswith('artifacts/captures/'):
                print(_('bst: restored %s (step %d)') %
                      (self.write_artifact(k, sha), j.applied + 1))

    def redo(self, count=1):
        j = self.need()
        if j.applied + count > len(j.steps):
            n = len(j.steps) - j.applied
            raise Error(ngettext('only %d step to redo',
                                 'only %d steps to redo', n) % n)
        self.goto(j.applied + count)

    def amend(self, n, word):
        j = self.need()
        if not 1 <= n <= j.applied:
            raise Error(_('no such step: %d') % n)
        new, old = j.meta['terms']
        s = j.steps[n - 1]
        s.role = role_for(word, j.meta['mode'], new, old)
        s.term = {'new': new, 'old': old, 'skip': 'skip'}[s.role]
        subj = gitx.subjects([s.rev]).get(s.rev, '')
        s.cmd = ['# %s: [%s] %s' % (s.term, s.rev, subj),
                 'git bisect %s %s' % (s.term, s.rev)]
        s.commit = None
        j.write(self.gd)
        self.apply_state(j)

    def set_note(self, n, text):
        j = self.need()
        if not 1 <= n <= j.applied:
            raise Error(_('no such step: %d') % n)
        j.steps[n - 1].note = text
        j.steps[n - 1].commit = None
        j.write(self.gd)
        self.write_log(j)

    def recapture(self, n):
        j = self.need()
        if not 1 <= n <= j.applied:
            raise Error(_('no such step: %d') % n)
        j.steps[n - 1].files.update(self.capture(j))
        j.steps[n - 1].commit = None
        j.write(self.gd)

    def set_meta(self, key, value):
        j = self.need()
        if key == 'mode' and value not in ('regression', 'fix'):
            raise Error(_('mode must be regression or fix'))
        terms = tuple(j.meta['terms'])
        if key == 'mode' and (value, terms) in (
                ('fix', ('bad', 'good')), ('regression', ('fixed', 'broken'))):
            raise Error(_("mode '%s' doesn't fit the session terms %s/%s "
                        "(--fix must be given at start)") % ((value,) + terms))
        if key == 'artifact':
            j.set_meta(artifacts=j.meta.get('artifacts', []) + [value])
        elif key in ('mode', 'desc', 'run'):
            j.set_meta(**{key: value})
        else:
            raise Error(_('unknown setting: %s') % key)
        j.write(self.gd)

    def reset(self, args=()):
        rc = gitx.passthru('bisect', 'reset', *args)
        if rc:
            raise Error(_('git bisect reset failed'))
        self.drop_journal()

    # -- sessions -------------------------------------------------------
    def auto_name(self, prefix):
        names = [r[len(prefix):] for r in gitx.refs(prefix)]
        if prefix == STACK:
            return '%03d' % (max([int(n) for n in names if n.isdigit()] or [0]) + 1)
        i = 1
        while 's%d' % i in names:
            i += 1
        return 's%d' % i

    def save(self, name=None, keep=False, force=False, prefix=SESS):
        j = self.need()
        if name:
            check_name(name)
        name = name or self.auto_name(prefix)
        ref = prefix + name
        if gitx.ref_value(ref) and not force:
            raise Error(_("'%s' exists (use --force)") % name)
        if j.meta['files'] != self.live_files():
            # some files (e.g. BISECT_TERMS) only appear after the start
            j.set_meta(files=self.live_files())
            j.write(self.gd)
        gitx.update_refs({ref: j.tip()})
        print(ngettext("bst: saved %(n)d step as '%(name)s'",
                       "bst: saved %(n)d steps as '%(name)s'", j.applied)
              % {'n': j.applied, 'name': name})
        if not keep:
            self.reset()
        return name

    def restore(self, name, drop=False, prefix=SESS):
        if self.running():
            raise Error(_('a bisect session is in progress '
                        '(save or reset it first)'))
        ref = prefix + name
        tip = gitx.ref_value(ref)
        if not tip:
            raise Error(_("no saved session '%s'") % name)
        j = load_journal(tip)
        files = dict(j.meta['files'])
        files.setdefault('BISECT_TERMS', '%s\n%s\n' % tuple(j.meta['terms']))
        files['BISECT_START'] = self.start_point() + '\n'
        for n, c in files.items():
            with open(self.path(n), 'w') as f:
                f.write(c)
        if j.meta.get('no_checkout'):
            gitx.run('update-ref', 'BISECT_HEAD', 'HEAD')
        j.write(self.gd)
        self.apply_state(j)
        if drop:
            gitx.update_refs({ref: None})

    def sessions(self, prefix):
        res = []
        for ref, tip in sorted(gitx.refs(prefix).items()):
            j = load_journal(tip)
            res.append((ref[len(prefix):], j))
        return res

    def push(self, **startargs):
        if not self.running():
            raise Error(_('no bisect session to push'))
        self.save(prefix=STACK)
        if startargs.get('revs') or startargs.get('paths'):
            self.start(**startargs)

    def pop(self, force=False):
        stack = sorted(gitx.refs(STACK))
        if not stack:
            raise Error(_('the stack is empty'))
        if self.running():
            j = self.sync()
            if j.applied and not self.finished() and not force:
                raise Error(_('the current session is unfinished (use --force)'))
            self.reset()
        name = stack[-1][len(STACK):]
        self.restore(name, drop=True, prefix=STACK)

    # -- automatic run ----------------------------------------------------
    def run_test(self, cmd, timeout=None):
        """Run `cmd` per step: exit 0 = bug absent, 125 = skip, other = bug."""
        while True:
            j = self.need()
            if self.finished():
                return
            if self.exhausted():
                print(_('bst: only skipped commits are left; stopping'))
                return
            env = dict(os.environ, BST_STEP=str(j.applied + 1),
                       BST_REV=self.current_rev() or '')
            sh = isinstance(cmd, str)
            sys.stdout.flush()
            p = subprocess.Popen(cmd, shell=sh, cwd=self.top, env=env,
                                 stdout=subprocess.PIPE,
                                 stderr=subprocess.STDOUT, text=True,
                                 errors='replace', start_new_session=True)
            timed_out = []

            def kill():
                timed_out.append(1)
                os.killpg(p.pid, signal.SIGKILL)
            timer = threading.Timer(timeout, kill) if timeout else None
            if timer:
                timer.start()
            tail = deque(maxlen=50)
            for line in p.stdout:
                sys.stdout.write(line)
                tail.append(line)
            rc = p.wait()
            if timer:
                timer.cancel()
            if timed_out:
                word, note = 'skip', 'run: timed out'
            elif rc == 0:
                word, note = 'no', ''
            elif rc == 125:
                word, note = 'skip', ''
            elif rc >= 126:
                raise Error(_('test exited with %d, aborting') % rc)
            else:
                word, note = 'yes', ''
            log = gitx.hash_data(''.join(tail).encode())
            self.answer(word, note=note, files={'run.log': log},
                        info={'exit': rc})
