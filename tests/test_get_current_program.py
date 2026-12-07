#!/usr/bin/env python3

import sys
from unittest.mock import Mock

sys.path.append('scripts/')

from rename_session_windows import Options, get_current_program

# `ps -A -opid,ppid,command` lines without the header
PANE = Mock(pane_pid='100')


def test_pane_process_is_the_program():
    # `new-window claude`: the shell execs claude, so the pane pid is claude and its children are tool shells
    ps = [b'100 1 claude', b'200 100 /bin/zsh -c source snapshot']
    assert get_current_program(ps, PANE, Options()) == 'claude'


def test_pane_process_program_args_hidden():
    ps = [b'100 1 codex resume']
    assert get_current_program(ps, PANE, Options(show_program_args=False)) == 'codex'


def test_login_shell_uses_child():
    ps = [b'100 1 -zsh', b'200 100 nvim foo']
    assert get_current_program(ps, PANE, Options()) == 'nvim foo'


def test_shell_only():
    assert get_current_program([b'100 1 /bin/zsh'], PANE, Options()) is None


def test_ignored_pane_process():
    ps = [b'100 1 yazi', b'200 100 file foo']
    assert get_current_program(ps, PANE, Options(ignored_programs=['yazi'])) is None


def test_other_pane_children_ignored():
    ps = [b'100 1 zsh', b'300 99 htop']
    assert get_current_program(ps, PANE, Options()) is None


def test_child_rename_script_skipped():
    ps = [b'100 1 zsh', b'200 100 python3 /p/scripts/rename_session_windows.py', b'300 100 htop']
    assert get_current_program(ps, PANE, Options()) == 'htop'


def test_ignored_child_skipped():
    ps = [b'100 1 zsh', b'200 100 sqlite3 db', b'300 100 htop']
    assert get_current_program(ps, PANE, Options(ignored_programs=['sqlite3'])) == 'htop'


def test_child_shell_script():
    ps = [b'100 1 zsh', b'200 100 /bin/bash /home/me/bin/deploy.sh prod']
    assert get_current_program(ps, PANE, Options()) == 'deploy.sh prod'
