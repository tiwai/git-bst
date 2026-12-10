# SPDX-License-Identifier: GPL-2.0-only
"""Message translation (gettext); falls back to the English originals."""
import gettext
import locale
import os

DOMAIN = 'git-bst'


def localedirs():
    here = os.path.dirname(os.path.realpath(__file__))
    env = os.environ.get('BST_LOCALEDIR')
    return [d for d in (env,
                        os.path.join(here, '..', '..', '..', 'share', 'locale'),
                        '/usr/share/locale') if d]


def _load():
    try:
        locale.setlocale(locale.LC_MESSAGES, '')
    except (locale.Error, AttributeError):
        pass
    for d in localedirs():
        try:
            return gettext.translation(DOMAIN, d)
        except OSError:
            pass
    return gettext.NullTranslations()


_t = _load()
_ = _t.gettext
ngettext = _t.ngettext
