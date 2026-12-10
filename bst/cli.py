# SPDX-License-Identifier: GPL-2.0-only
"""Command line interface of git-bst."""
import argparse
import os
import subprocess
import sys

from . import __version__, gitx
from .i18n import _
from .core import SESS, STACK, Bst
from .gitx import Error
from .model import fmt_time, label_of

ANSWERS = ('yes', 'no', 'skip', 'good', 'bad', 'old', 'new', 'fixed', 'broken')


def short(rev):
    return rev[:12]


def pick_step(j, arg):
    n = j.applied if arg is None else arg
    if not 1 <= n <= len(j.steps):
        raise Error(_('no such step: %s') % n)
    return n, j.steps[n - 1]


def edit_text(text):
    return gitx.edit_text(text).strip()


def arts(s):
    return {k: v for k, v in s.files.items() if k.startswith('artifacts/')}


# -- commands -----------------------------------------------------------
def cmd_celebrate(b, a):
    import os
    from . import effects
    if not sys.stdout.isatty():
        raise Error(_('celebrate needs a terminal'))
    w, h = os.get_terminal_size()
    effects.fireworks(effects.text_cells(['git bst', 'Well done!'], h, w),
                      h, w, secs=a.secs)


def cmd_start(b, a):
    b.start('fix' if a.fix else 'regression', a.revs, a.paths, a.desc or '',
            a.run or '', a.artifact, a.first_parent, a.no_checkout,
            a.reset_when_found)


def cmd_answer(b, a):
    b.answer(a.word, a.rev, a.message, force=a.force)


def cmd_undo(b, a):
    b.undo(a.count, a.keep)


def cmd_redo(b, a):
    b.redo(a.count)


def cmd_pick(b, a):
    b.pick(a.rev)


def cmd_amend(b, a):
    b.amend(a.step, a.word)


def cmd_note(b, a):
    j = b.need()
    n, s = pick_step(j, a.step)
    text = a.message if a.message is not None else edit_text(s.note)
    b.set_note(n, text)


def cmd_set(b, a):
    b.set_meta(a.key, a.value)


def cmd_reset(b, a):
    b.reset(a.args)


def cmd_save(b, a):
    b.save(a.name, a.keep, a.force)


def cmd_restore(b, a):
    b.restore(a.name, a.drop)


def cmd_drop(b, a):
    ref = (STACK if a.stack else SESS) + a.name
    if not gitx.ref_value(ref):
        raise Error(_("no such entry '%s'") % a.name)
    gitx.update_refs({ref: None})


def cmd_list(b, a):
    for title, prefix in (('stack', STACK), ('saved', SESS)):
        for name, j in b.sessions(prefix):
            print(('%-6s %-8s %3d steps  %-10s %s') % (
                title, name, j.applied, j.meta['mode'], j.meta['desc']))


def cmd_push(b, a):
    b.push(mode='fix' if a.fix else 'regression', revs=a.revs, paths=a.paths,
           desc=a.desc or '', run=a.run or '', artifacts=a.artifact,
           first_parent=a.first_parent, no_checkout=a.no_checkout,
           reset_when_found=a.reset_when_found)


def cmd_pop(b, a):
    b.pop(a.force)


def cmd_run(b, a):
    cmd = a.cmd[1:] if a.cmd[:1] == ['--'] else a.cmd
    if not cmd:
        j = b.need()
        cmd = j.meta.get('run')
        if not cmd:
            raise Error(_('no test command (give one, or set it with: '
                        'git bst set run CMD)'))
    b.run_test(cmd, a.timeout)


def cmd_status(b, a):
    j = b.sync()
    if not j:
        print(_('No bisect session in progress.'))
        return
    m = j.meta
    new, old = m['terms']
    print(_('Session : %s') % (m['desc'] or '(no description)'))
    print(_('Mode    : find-%s  (%s = yes, %s = no)') % (
        m['mode'], *((old, new) if m['mode'] == 'fix' else (new, old))))
    print(_('Steps   : %d answered%s') % (
        j.applied, ', %d undone (redo available)' % (len(j.steps) - j.applied)
        if j.applied < len(j.steps) else ''))
    if b.finished():
        print(_('State   : finished'))
    cur = b.current_rev()
    if cur:
        print(_('Current : %s %s') % (short(cur), gitx.subjects([cur]).get(cur, '')))
    left = b.range_left(j)
    if left:
        print(_('Range   : ~%s revisions, ~%s steps left') % left)
    if j.applied:
        s = j.steps[j.applied - 1]
        print(_('Last    : #%d %s %s%s') % (j.applied, label_of(m['mode'], s.role),
              short(s.rev), '  ' + s.note.splitlines()[0] if s.note else ''))


def cmd_log(b, a):
    j = b.need()
    subj = gitx.subjects([s.rev for s in j.steps])
    print(_('  #  ans  commit        N A  subject / note'))
    for i, s in enumerate(j.steps, 1):
        print(('%s%3d  %-4s %s  %s %s  %s') % (
            ' ' if i <= j.applied else 'x', i, label_of(j.meta['mode'], s.role),
            short(s.rev), 'N' if s.note else '-', 'A' if arts(s) else '-',
            subj.get(s.rev, '')))
        if s.note:
            for l in s.note.splitlines():
                print('       | ' + l)


def cmd_show(b, a):
    j = b.need()
    n, s = pick_step(j, a.step)
    print(_('Step    : %d%s') % (n, '  (undone)' if n > j.applied else ''))
    print(_('Answer  : %s (%s)') % (label_of(j.meta['mode'], s.role), s.term))
    print(_('Commit  : %s %s') % (s.rev, gitx.subjects([s.rev]).get(s.rev, '')))
    print(_('Time    : %s') % fmt_time(s.info.get('ts')))
    if 'exit' in s.info:
        print(_('Exit    : %s') % s.info['exit'])
    if s.note:
        print('Note    : ' + s.note.replace('\n', '\n          '))
    for k, sha in sorted(s.files.items()):
        print(_('File    : %-40s %s bytes') % (k, gitx.out('cat-file', '-s', sha)))


def cmd_capture(b, a):
    j = b.need()
    n, __ = pick_step(j, a.step)
    b.recapture(n)


def cmd_artifact(b, a):
    j = b.need()
    if a.what == 'list':
        for i, s in enumerate(j.steps, 1):
            for k in sorted(arts(s)):
                print(('%3d  %s') % (i, k[len('artifacts/'):]))
        return
    if a.what == 'diff':
        s1, s2 = pick_step(j, a.step)[1], pick_step(j, a.step2)[1]
        for k in sorted(set(arts(s1)) & set(arts(s2))):
            if a.path and k != 'artifacts/' + a.path:
                continue
            if s1.files[k] == s2.files[k]:
                print(_('%s: unchanged') % k[len('artifacts/'):])
            else:
                print(_('=== %s (step %d -> %d)') % (k[len('artifacts/'):],
                                                  a.step, a.step2))
                gitx.passthru('--no-pager', 'diff', s1.files[k], s2.files[k])
        return
    if a.what == 'add':
        n = pick_step(j, a.step)[0]
        for f in a.files:
            print(_('added %s to step %d') % (b.add_artifact(n, f), n))
        return
    if a.what in ('edit', 'rm'):
        n = pick_step(j, a.step)[0]
        k = 'artifacts/' + a.path
        if a.what == 'rm':
            b.rm_artifact(n, k)
        elif not b.edit_artifact(n, k):
            print(_('unchanged'))
        return
    __, s = pick_step(j, a.step)
    k = 'artifacts/' + a.path
    if k not in s.files:
        raise Error(_("step has no artifact '%s'") % a.path)
    data = subprocess.run(['git', 'cat-file', 'blob', s.files[k]],
                          capture_output=True, check=True).stdout
    if a.what == 'cat':
        sys.stdout.flush()
        sys.stdout.buffer.write(data)
        return
    print(_('restored %s') % b.write_artifact(k, s.files[k]))


# -- parser ---------------------------------------------------------------
def start_opts(p):
    p.add_argument('--fix', action='store_true',
                   help=_('find a fix instead of a regression'))
    p.add_argument('--desc', help=_('description of the bisection goal'))
    p.add_argument('--run', help=_('default test command for "run"'))
    p.add_argument('--artifact', action='append', default=[],
                   help=_('file to save at each step (repeatable)'))
    p.add_argument('--first-parent', action='store_true')
    p.add_argument('--no-checkout', action='store_true')
    p.add_argument('--reset-when-found', nargs='?', const='', metavar='WHERE')
    p.add_argument('revs', nargs='*', metavar='rev',
                   help=_('<new> [<old>...]; paths may follow "--"'))


def build_parser():
    ap = argparse.ArgumentParser(
        prog='git bst', description=_('Enhanced front end for git bisect.'))
    ap.add_argument('--version', action='version',
                    version='git-bst %s' % __version__)
    sub = ap.add_subparsers(dest='cmd', metavar='<command>')

    def add(name, func, help, **kw):
        p = sub.add_parser(name, help=help, description=help, **kw)
        p.set_defaults(func=func)
        return p

    start_opts(add('start', cmd_start, _('start a bisection')))
    for w in ANSWERS:
        p = add(w, cmd_answer, _('answer "%s"') % w if w in ('yes', 'no', 'skip')
                else _('same as yes/no, using the git term'))
        p.set_defaults(word=w)
        p.add_argument('rev', nargs='?')
        p.add_argument('-m', '--message', help=_('note for this step'))
        p.add_argument('-f', '--force', action='store_true',
                       help=_('allow the opposite answer for a commit already '
                            'answered'))
    p = add('undo', cmd_undo, _('roll back the last answer(s)'))
    p.add_argument('count', nargs='?', type=int, default=1)
    p.add_argument('--keep', action='store_true',
                   help=_('leave the files (e.g. .config) alone instead of '
                        'restoring those of the undone step'))
    p = add('redo', cmd_redo, _('redo undone answer(s)'))
    p.add_argument('count', nargs='?', type=int, default=1)
    p = add('pick', cmd_pick, _('test the given commit next (instead of the '
                                  'suggested one)'))
    p.add_argument('rev')
    p = add('amend', cmd_amend, _('change the answer of a past step'))
    p.add_argument('step', type=int)
    p.add_argument('word')
    p = add('note', cmd_note, _('set the note of a step (default: last)'))
    p.add_argument('step', nargs='?', type=int)
    p.add_argument('-m', '--message')
    p = add('set', cmd_set, _('change session setting: mode|desc|run|artifact'))
    p.add_argument('key')
    p.add_argument('value')
    add('status', cmd_status, _('show the session status'))
    add('log', cmd_log, _('list answered steps'))
    p = add('show', cmd_show, _('show a step in detail'))
    p.add_argument('step', nargs='?', type=int)
    p = add('capture', cmd_capture, _('re-capture artifacts into a step'))
    p.add_argument('step', nargs='?', type=int)
    p = add('artifact', cmd_artifact, _('list/diff/cat/restore/add/edit/rm saved artifacts'))
    asub = p.add_subparsers(dest='what', metavar='<what>', required=True)
    asub.add_parser('list').set_defaults(what='list')
    q = asub.add_parser('diff', help=_('diff <step> <step2> [path]'))
    q.add_argument('step', type=int)
    q.add_argument('step2', type=int)
    q.add_argument('path', nargs='?')
    q = asub.add_parser('add', help=_('add <step> <file>... from the disk'))
    q.add_argument('step', type=int)
    q.add_argument('files', nargs='+', metavar='file')
    for w in ('cat', 'restore', 'edit', 'rm'):
        q = asub.add_parser(w, help=_('%s <step> <path>') % w)
        q.add_argument('step', type=int)
        q.add_argument('path')
    p = add('save', cmd_save, _('save the session and end it'))
    p.add_argument('name', nargs='?')
    p.add_argument('--keep', action='store_true', help=_('keep it running'))
    p.add_argument('-f', '--force', action='store_true')
    p = add('restore', cmd_restore, _('restore a saved session'))
    p.add_argument('name')
    p.add_argument('--drop', action='store_true')
    p = add('drop', cmd_drop, _('delete a saved session'))
    p.add_argument('name')
    p.add_argument('--stack', action='store_true')
    add('list', cmd_list, _('list saved and stacked sessions'))
    start_opts(add('push', cmd_push, _('stack the session; optionally start another')))
    p = add('pop', cmd_pop, _('end the current session; restore the stacked one'))
    p.add_argument('-f', '--force', action='store_true')
    p = add('run', cmd_run, _('automate: exit 0 = bug absent, 125 = skip, '
                              'else bug present'))
    p.add_argument('--timeout', type=int, help=_('seconds; a timeout skips'))
    p.add_argument('cmd', nargs=argparse.REMAINDER)
    p = add('celebrate', cmd_celebrate, _('preview the finish fireworks'))
    p.add_argument('--secs', type=float, default=4.0)
    p = add('reset', cmd_reset, _('end the session (git bisect reset)'))
    p.add_argument('args', nargs='*')
    return ap


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    paths = []
    if argv and argv[0] in ('start', 'push') and '--' in argv:
        i = argv.index('--')
        argv, paths = argv[:i], argv[i + 1:]
    ap = build_parser()
    a = ap.parse_args(argv)
    a.paths = paths
    try:
        b = Bst()
        if getattr(a, 'func', None):
            a.func(b, a)
        elif sys.stdin.isatty() and sys.stdout.isatty():
            from . import tui
            tui.main(b)
        else:
            cmd_status(b, a)
    except Error as e:
        print('bst: %s' % e, file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    return 0
