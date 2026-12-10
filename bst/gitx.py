# SPDX-License-Identifier: GPL-2.0-only
"""Thin wrappers around the git command line."""
import os
import shlex
import subprocess
import sys
import tempfile

from .i18n import _


class Error(Exception):
    pass


def run(*args, input=None, check=True, env=None, binary=False):
    # keep git's messages in English: we may parse them
    e = dict(os.environ, LC_MESSAGES='C', **(env or {}))
    p = subprocess.run(('git',) + args, input=input, capture_output=True,
                       env=e, text=not binary)
    if check and p.returncode:
        err = p.stderr.decode(errors='replace') if binary else p.stderr
        raise Error(_('git %s: %s') % (' '.join(args[:2]), err.strip()))
    return p


def out(*args, **kw):
    return run(*args, **kw).stdout.rstrip('\n')


def passthru(*args):
    """Run git on the terminal; return its exit status."""
    sys.stdout.flush()
    sys.stderr.flush()
    return subprocess.call(('git',) + args)


def gitdir():
    return out('rev-parse', '--absolute-git-dir')


def toplevel():
    return out('rev-parse', '--show-toplevel')


def rev_parse(rev):
    return out('rev-parse', '--verify', '-q', rev + '^{commit}')


def ref_value(ref):
    return run('rev-parse', '-q', '--verify', ref,
               check=False).stdout.strip() or None


def refs(prefix):
    res = {}
    for line in out('for-each-ref', '--format=%(refname) %(objectname)',
                    prefix).splitlines():
        name, sha = line.split()
        res[name] = sha
    return res


def update_refs(updates):
    """Apply {ref: sha} updates; a None value deletes the ref."""
    lines = []
    for ref, sha in updates.items():
        if sha is None:
            if ref_value(ref):
                lines.append('delete %s\n' % ref)
        else:
            lines.append('update %s %s\n' % (ref, sha))
    if lines:
        run('update-ref', '--stdin', input=''.join(lines))


def subjects(revs):
    res = {}
    revs = sorted(set(revs))
    if revs:
        for line in out('log', '--no-walk=unsorted', '--format=%H %s',
                        *revs).splitlines():
            sha, __, subj = line.partition(' ')
            res[sha] = subj
    return res


def neighbors(rev, tips, n=100):
    """[(sha, subject)] newest first: up to n commits leading from rev to
    the tips (rev excluded), rev itself, then n of its ancestors."""
    def log(*a):
        p = run('log', '--topo-order', '--format=%H %s', '-n%d' % n, *a,
                check=False)
        return [tuple(l.split(' ', 1)) if ' ' in l else (l, '')
                for l in p.stdout.splitlines()]
    newer = []
    if tips:
        newer = log('--ancestry-path', '%s..%s' % (rev, tips[0]),
                    *tips[1:])
    return newer + log(rev)


def config_all(key):
    p = run('config', '--get-all', key, check=False)
    return p.stdout.splitlines() if p.returncode == 0 else []


def config_regexp(pattern):
    p = run('config', '--get-regexp', pattern, check=False)
    return [l.split(' ', 1) for l in p.stdout.splitlines()
            if ' ' in l] if p.returncode == 0 else []


def hash_data(data):
    return run('hash-object', '-w', '--stdin', input=data,
               binary=True).stdout.decode().strip()


def hash_file(path):
    return out('hash-object', '-w', '--no-filters', '--', path)


def ident_env():
    """Fallback identity so that journal commits never fail."""
    if not hasattr(ident_env, 'val'):
        ok = (run('var', 'GIT_COMMITTER_IDENT', check=False).returncode == 0 and
              run('var', 'GIT_AUTHOR_IDENT', check=False).returncode == 0)
        ident_env.val = {} if ok else {
            'GIT_AUTHOR_NAME': 'git-bst', 'GIT_AUTHOR_EMAIL': 'git-bst@localhost',
            'GIT_COMMITTER_NAME': 'git-bst',
            'GIT_COMMITTER_EMAIL': 'git-bst@localhost'}
    return ident_env.val


def write_tree(entries, tmpdir):
    """Make a tree from {path: blob sha} using a throw-away index."""
    idx = os.path.join(tmpdir, 'bst-index.%d' % os.getpid())
    env = {'GIT_INDEX_FILE': idx}
    info = ''.join('100644 %s\t%s\n' % (sha, path)
                   for path, sha in sorted(entries.items()))
    try:
        run('update-index', '--add', '--index-info', input=info, env=env)
        return out('write-tree', env=env)
    finally:
        if os.path.exists(idx):
            os.unlink(idx)


def commit_tree(tree, parents, msg):
    args = ['commit-tree', tree, '-m', msg]
    for p in parents:
        args += ['-p', p]
    return out(*args, env=ident_env())


def tree_files(commit):
    res = {}
    for line in out('ls-tree', '-r', commit).splitlines():
        meta, path = line.split('\t', 1)
        res[path] = meta.split()[2]
    return res


class Cat:
    """Persistent `git cat-file --batch` for reading many blobs."""

    def __init__(self):
        self.p = subprocess.Popen(['git', 'cat-file', '--batch'],
                                  stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE)

    def get(self, sha):
        self.p.stdin.write(sha.encode() + b'\n')
        self.p.stdin.flush()
        hdr = self.p.stdout.readline().split()
        if len(hdr) != 3:
            raise Error(_('missing object %s') % sha)
        data = self.p.stdout.read(int(hdr[2]))
        self.p.stdout.read(1)
        return data

    def close(self):
        self.p.stdin.close()
        self.p.wait()
        self.p.stdout.close()


def edit_text(text, suffix='.txt'):
    """Edit `text` with the user's git editor; return the result."""
    fd, path = tempfile.mkstemp(prefix='BST_EDIT_', suffix=suffix)
    with os.fdopen(fd, 'w') as f:
        f.write(text)
    try:
        if subprocess.call('%s %s' % (out('var', 'GIT_EDITOR'),
                                      shlex.quote(path)), shell=True):
            raise Error(_('editor failed'))
        with open(path) as f:
            return f.read()
    finally:
        os.unlink(path)
