# git-bst

A front end for `git bisect` adding rollback, saved/stacked sessions,
find-fix mode and per-step notes/artifacts (e.g. kernel `.config`).
It drives plain `git bisect`; the on-disk state stays compatible, so
`git bisect`, `gitk` and friends keep working on the same session.

## Installation

Requirements: Python 3.7+ (tested with 3.13) and a git with per-worktree
`refs/worktree/` support (tested with 2.53).  No other dependencies.

    make install                  # to ~/.local; make sure ~/.local/bin is in $PATH
    make install prefix=/usr/local
    make uninstall

This puts `git-bst` and its `bst/` package under `$(prefix)/lib/git-bst`,
links `git-bst` into `$(prefix)/bin` (git then finds it as `git bst`) and
installs the man page `git-bst.1` under `$(prefix)/share/man/man1`.
`git bst --help` shows that man page; `git bst -h` prints a short usage.
If `man` doesn't find it, add `$(prefix)/share/man` to `MANPATH`.

Without installing, run it in place from a checkout, or link the script
(it resolves symlinks to find its package):

    ln -s "$PWD/git-bst" ~/bin/git-bst

## Quick tour

    git bst                              # full-screen interface (below)
    git bst start [--fix] [--desc TEXT] [--run CMD] <new> [<old>...] [-- paths]
    git bst yes | no | skip [-m NOTE]    # "does the bug reproduce?"
    git bst undo [N] [--keep] / redo [N]      # roll back, one checkout only
    git bst pick <rev>                        # test this commit next
    git bst amend STEP yes|no|skip       # fix a wrong past answer
    git bst log | status | show [STEP]
    git bst note [STEP] [-m TEXT]
    git bst save [NAME] [--keep] / restore NAME / list / drop NAME
                                         # NAME: letters, digits, _ - . only
    git bst push [start args] / pop      # nested bisection
    git bst run [--timeout S] -- CMD...  # automatic
    git bst artifact list | diff A B [PATH] | cat N PATH | restore N PATH
    git bst artifact add N FILE... | edit N PATH | rm N PATH
    git bst set mode|desc|run|artifact VALUE
    git bst reset

`<new>` is the first revision of the pair: the bad one when finding a
regression, the fixed one with `--fix`.  The answer words `good`, `bad`,
`old`, `new`, `fixed`, `broken` work too.

Sessions started with plain `git bisect` are adopted automatically.

### Full-screen interface

A bare `git bst` on a terminal opens a curses interface (Python standard
library only) that offers every operation; `?` lists the keys.

* No session: `n` starts one (asks for mode, revisions, description, test
  command, paths, files to save at each step), `L` lists saved and stacked sessions.
* Running session: the step list with the selected step's details below.
  `y`/`n`/`s` answer, `u`/`r` undo and
  redo, `e` amends the selected step, `m` edits its note (right after an
  answer, that is the answered step), `a` adds, edits,
  views, diffs, restores or removes its saved files (a file
  browser picks the file; it can also set files to capture at every
  answer, e.g. before the first answer), `A` runs a test
  command, `v` lists the commits still in range, `S` saves, `L` picks a session, `P`/`p` push and
  pop, `x` resets, `q` quits (the session stays as it is).

Colors follow the terminal background: `T` cycles the themes `auto`,
`dark`, `light`, `solarized` and `mono` and remembers the choice in
`git config --global bst.theme` (also settable by hand, or with the
`BST_THEME` environment variable).  `auto` looks at `COLORFGBG`, then
asks the terminal for its background color, and falls back to dark.
Single colors can be overridden, e.g.
`git config bst.color.sel "black cyan bold"` (see git-bst(1));
`NO_COLOR` turns colors off.

It is only a view: everything goes through the same code as the commands,
so both can be mixed.  Without a terminal, bare `git bst` prints the status.

### Find-fix mode

`--fix` uses the terms `broken` (old) and `fixed` (new).  `yes` always
means "the bug is still there", so no good/bad inversion is needed.

### `run`

The test passes (exit 0) when the bug is absent: 0 = no, 125 = skip,
126/127 and >= 128 abort, anything else = yes.  Same in both modes.
A timeout counts as skip.  `BST_STEP` and `BST_REV` are exported.

### Notes and artifacts

    git config --add bst.artifact .config        # files/globs to save
    git config bst.capture.kver 'make -s kernelrelease'   # command output
    # optional: run a command when the bisection finishes; env: BST_EVENT,
    # BST_REV, BST_TERM, BST_MODE, BST_STEPS; in the TUI BST_SCREEN is the
    # screen as ANSI text.  contrib/bst-finish-effect runs terminaltexteffects
    # (tte) on it.
    git config bst.hook.finished /path/to/contrib/bst-finish-effect
    # built-in alternative: fireworks when the bisection finishes
    git config bst.celebrate true
    git bst celebrate                  # preview

They are captured when a step is answered.  `undo` writes back the
files of the undone step (the config used when that commit was tested);
`undo --keep` leaves the files in the work tree alone.
Files can also be added to a step by hand (`artifact add 3 dmesg.txt`),
edited in `$GIT_EDITOR` (`artifact edit 3 .config`) or removed (`artifact rm`).  Notes (`-m`) are also written
to `BISECT_LOG` as `# note:` comments, which `git bisect replay` ignores.

## Examples

Find a regression by hand, keeping the kernel config of every build:

    git config --add bst.artifact .config
    git bst start --desc "no HDMI audio" v6.8 v6.6    # <bad> <good>
    # build, boot, test, then:
    git bst yes -m "no sound card listed"             # bug reproduces
    git bst no  -m "works, HDMI codec present"
    git bst artifact diff 1 2 .config                 # what differed?
    git bst log

Made a wrong answer (answering the same commit the other way is refused
unless `--force` is given, as git can't handle the contradiction):

    git bst no                    # oops, the bug did reproduce on this one
    git bst undo                  # back one step, one checkout only;
                                  # puts back the .config used then
    git bst yes                   # answer the same commit again, correctly
    git bst undo --keep           # (undo, but leave .config alone)
    git bst amend 3 yes           # or flip an older step, keep the others

Find which commit fixed a bug (`yes` still means "bug is there"):

    git bst start --fix --desc "when was the oops fixed" v6.10 v6.5
    git bst yes
    git bst no

Interrupt for other work, then continue:

    git bst save audio            # ends the session, returns to your branch
    ... other work ...
    git bst restore audio

A different bug shows up in the middle:

    git bst push --desc "unrelated oops" HEAD v6.6   # stack, start a new one
    ... bisect it ...
    git bst pop                   # back to the stacked session

Automatic bisection (exit 0 = bug absent, 125 = skip, else bug present):

    git bst start v6.8 v6.6
    git bst run --timeout 600 -- ./build-and-test.sh

Start from what you have, without knowing a good commit yet:

    git bst start                 # no revisions
    # build and test the current HEAD, then
    git bst yes                   # saves HEAD's .config as step 1
    git checkout v6.6             # move around with plain git
    # build and test it, then
    git bst no                    # saves this .config as step 2; bisecting begins

Files are taken from the work tree when you answer, so build first and
answer while that commit is checked out.  `git bst no <rev>` for a commit
that is not checked out answers it but saves no files.

Add details after a plain `git bst start`:

    git bst start
    git bst set desc "flaky on ARM"
    git bst set run "./test.sh"
    git bst yes <bad-rev>
    git bst no <good-rev>
    git bst run

## Implementation

git-bst keeps no database and no files of its own.  Everything lives in
the repository where you bisect, as ordinary git refs and objects.
The objects are shared by all worktrees; which refs are per worktree is
shown below.

### Where things are stored

| What | Where |
|---|---|
| Answers (what `git bisect` itself uses) | `.git/BISECT_LOG`, `.git/BISECT_*`, `refs/bisect/*` (per worktree) |
| Live journal: description, mode, per-step notes and artifacts | commit chain at `refs/worktree/bst/journal` (per worktree) |
| Undone steps, for `redo` | `refs/worktree/bst/redo` (tip of the full chain) |
| Saved sessions (`save`) | `refs/bst/sessions/<name>` (shared by worktrees) |
| Stacked sessions (`push`) | `refs/bst/stack/<NNN>` (shared by worktrees) |
| Notes | the journal, and `# note:` comments in `BISECT_LOG` |
| Artifacts (e.g. `.config`) | blobs in the journal |

### The journal

It is a chain of commits (first parents), oldest first:

    root   "bst: start"            tree: meta.json, log
    step 1 "bst: step 1 bad <sha>" tree: step.json, log, note,
    step 2 ...                           artifacts/<path>, artifacts/captures/<name>, run.log

* `meta.json`: mode (regression/fix), description, run command, extra
  artifact patterns, the terms, and a copy of git's `BISECT_START`,
  `BISECT_TERMS`, `BISECT_NAMES`, ... files, needed to restore a session.
* `step.json`: answer (term, revision, time, test exit code); `log`: the
  lines this step contributes to `BISECT_LOG`; `note`: your note.
* Artifacts are plain blobs named `artifacts/<path relative to the top
  directory>`; files outside it go to `artifacts/_abs/<path>`; output of
  `bst.capture.<name>` commands to `artifacts/captures/<name>`.  Identical
  content is stored once, so many similar `.config` files cost little.
* The tested revision is an extra parent of its step commit (the start
  revisions of step 1), so those commits survive `git gc`.

Building these commits checks nothing out and does not touch your index
(a temporary one is used).

### Operations

* Every command first *syncs*: it reads `BISECT_LOG`, and imports answers
  made with plain `git bisect` into the journal.  A session started
  without git-bst is adopted this way.
* A new answer runs `git bisect <term>`, captures the artifacts, and
  appends one commit.
* `undo`/`redo`/`amend` only move or rewrite the journal refs; then
  `refs/bisect/*` and `BISECT_LOG` are rebuilt from the applied steps,
  followed by one `git bisect next` (the only checkout).
* `save` copies the journal tip ref to `refs/bst/sessions/<name>` (no data
  is copied) and ends the live session.  `restore` writes the `BISECT_*`
  files and refs back from that commit chain.  `push`/`pop` do the same
  with `refs/bst/stack/`.
* `reset` deletes the live journal refs.  Its objects become unreachable
  and are removed by a later `git gc`; saved sessions stay until `drop`.

### Looking at it with plain git

    git for-each-ref refs/bst refs/worktree/bst
    git log --first-parent --format='%h %s' refs/bst/sessions/s1
    git ls-tree -r refs/bst/sessions/s1                 # latest step
    git show refs/bst/sessions/s1~2:artifacts/.config   # config of step N-2
    git show refs/bst/sessions/s1~2:note

Being ordinary refs, sessions can be shared with another repository:

    git push <remote> refs/bst/sessions/s1
    git fetch <remote> +refs/bst/sessions/s1:refs/bst/sessions/s1
    git bst restore s1

## Translations

Messages go through gettext (domain `git-bst`, stdlib only); without a
catalog the English text is used.  `make install` compiles `po/*.po`
into `$(localedir)/<lang>/LC_MESSAGES/git-bst.mo`; `BST_LOCALEDIR`
overrides the search path.  Command names, options, key bindings and
answer words are not translated, and git is always run with
`LC_MESSAGES=C`.  The man page is English only.

To add a language: `msginit -i po/git-bst.pot -l xx -o po/xx.po`, edit
it and add `xx` to `po/LINGUAS`.  After changing strings run
`make update-po`.

## Limitations

* `restore` makes the *current* branch/HEAD the point `reset` returns to.
* A session with no answers beyond the start revisions does not protect
  those revisions from `gc` once saved.
* The full-screen interface has no mouse support and shows notes as a
  single line when editing (use `git bst note` for an editor).

## Tests

    make test

## Credits

This project is part of SUSE Hackweek:
<https://hackweek.opensuse.org/26/projects/enhance-git-bisection>

## License

GPL-2.0-only, the same as git itself; see `LICENSE`.  Every source file
carries an SPDX identifier.
