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

    git bst start [--fix] [--desc TEXT] [--run CMD] <new> [<old>...] [-- paths]
    git bst yes | no | skip [-m NOTE]    # "does the bug reproduce?"
    git bst undo [N] [--keep] / redo [N]      # roll back, one checkout only
    git bst amend STEP yes|no|skip       # fix a wrong past answer
    git bst log | status | show [STEP]
    git bst note [STEP] [-m TEXT]
    git bst save [NAME] [--keep] / restore NAME / list / drop NAME
    git bst push [start args] / pop      # nested bisection
    git bst run [--timeout S] -- CMD...  # automatic
    git bst artifact list | diff A B [PATH] | cat N PATH | restore N PATH
    git bst set mode|desc|run|artifact VALUE
    git bst reset

`<new>` is the first revision of the pair: the bad one when finding a
regression, the fixed one with `--fix`.  The answer words `good`, `bad`,
`old`, `new`, `fixed`, `broken` work too.

Sessions started with plain `git bisect` are adopted automatically.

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

They are captured when a step is answered.  `undo` writes back the
files of the undone step (the config used when that commit was tested);
`undo --keep` leaves the files in the work tree alone.  Notes (`-m`) are also written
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

Add details after a plain `git bst start`:

    git bst start
    git bst set desc "flaky on ARM"
    git bst set run "./test.sh"
    git bst yes <bad-rev>
    git bst no <good-rev>
    git bst run

## How it works

* Answers live in git's own `BISECT_LOG` and `refs/bisect/*`.  Undo,
  redo and amend rewrite those and run one `git bisect next`.
* The journal is a commit chain at `refs/worktree/bst/journal`
  (`.../redo` holds undone steps).  Each step commit has `step.json`,
  `log`, optional `note`, and `artifacts/<path>` blobs; tested revisions
  are extra parents, so they survive `git gc`.
* `save` stores the journal tip at `refs/bst/sessions/<name>`; the stack
  uses `refs/bst/stack/<n>`.  Both are shared between worktrees.

## Limitations

* `restore` makes the *current* branch/HEAD the point `reset` returns to.
* A session with no answers beyond the start revisions does not protect
  those revisions from `gc` once saved.
* Run `git bst` for a status summary; the TUI is not implemented yet.

## Tests

    make test

## License

GPL-2.0-only, the same as git itself; see `LICENSE`.  Every source file
carries an SPDX identifier.
