#!/usr/bin/env python3

import subprocess
import sys
from unittest.mock import Mock

import pytest

sys.path.append('scripts/')

from rename_session_windows import IconStyle, Options, get_option, git_label, git_program_name, program_with_path

GIT_PROGRAMS = Options(git_programs=['claude', 'codex'])


@pytest.fixture(autouse=True)
def isolated_git(monkeypatch):
    # user config (signing, hooks, default branch) must not change the result
    monkeypatch.setenv('GIT_CONFIG_GLOBAL', '/dev/null')
    monkeypatch.setenv('GIT_CONFIG_NOSYSTEM', '1')


def git(path, *args):
    return subprocess.run(['git', '-C', str(path), *args], check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def repo(tmp_path):
    path = tmp_path / 'myrepo'
    path.mkdir()
    git(path, 'init', '-q', '-b', 'main')
    git(path, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '--allow-empty', '-m', 'init')
    return path


def test_repo_root(repo):
    assert git_label(str(repo)) == ('myrepo', 'main')


def test_subdir(repo):
    (repo / 'sub').mkdir()
    assert git_label(str(repo / 'sub')) == ('myrepo', 'main')


def test_tilde_path(repo, monkeypatch):
    # use_tilde rewrites pane paths to ~/...
    monkeypatch.setenv('HOME', str(repo.parent))
    assert git_label('~/myrepo') == ('myrepo', 'main')


def test_worktree_shows_main_repo(repo, tmp_path):
    git(repo, 'worktree', 'add', '-q', '-b', 'feat', str(tmp_path / 'wt'))
    assert git_label(str(tmp_path / 'wt')) == ('myrepo', 'feat')


def test_bare_repo_worktree(repo, tmp_path):
    bare = tmp_path / 'proj.git'
    git(tmp_path, 'clone', '-q', '--bare', str(repo), str(bare))
    git(bare, 'worktree', 'add', '-q', str(tmp_path / 'wt'), 'main')
    assert git_label(str(tmp_path / 'wt')) == ('proj', 'main')


def test_detached_head_shows_sha(repo):
    git(repo, 'checkout', '-q', '--detach')
    assert git_label(str(repo)) == ('myrepo', git(repo, 'rev-parse', 'HEAD')[:7])


def test_not_a_repo(tmp_path):
    assert git_label(str(tmp_path)) is None


def test_missing_dir(tmp_path):
    assert git_label(str(tmp_path / 'gone')) is None


def test_git_program_drops_args(repo):
    assert git_program_name('codex resume', str(repo), GIT_PROGRAMS) == 'codex:myrepo@main'


def test_not_a_git_program(repo):
    assert git_program_name('htop', str(repo), GIT_PROGRAMS) is None


def test_git_program_outside_repo(tmp_path):
    assert git_program_name('claude', str(tmp_path), GIT_PROGRAMS) is None


def test_git_program_no_path():
    assert git_program_name('claude', None, GIT_PROGRAMS) is None


def test_git_format_program_and_branch(repo):
    options = Options(git_programs=['codex'], git_format='{program}@{branch}')
    assert git_program_name('codex resume', str(repo), options) == 'codex@main'


def test_git_format_program_and_repo(repo):
    options = Options(git_programs=['claude'], git_format='{program}:{repo}')
    assert git_program_name('claude', str(repo), options) == 'claude:myrepo'


def test_git_format_uses_program_icon(repo):
    options = Options(
        git_programs=['claude'],
        git_format='{program}@{branch}',
        icon_style=IconStyle.ICON,
        custom_icons={'claude': 'C'},
    )
    assert git_program_name('claude', str(repo), options) == 'C@main'


def test_git_format_invalid_keeps_default(repo):
    for bad in ['{program}:{dir}', '{program', '{0}']:
        options = Options(git_programs=['claude'], git_format=bad)
        assert git_program_name('claude', str(repo), options) == 'claude:myrepo@main'


def test_git_format_unquoted_tmux_value():
    # `{program}:{repo}` is not valid python, so it must not go through eval
    server = Mock()
    server.cmd.return_value.stdout = ['{program}:{repo}@{branch}']
    assert get_option(server, 'git_format', None) == '{program}:{repo}@{branch}'


def test_git_format_quoted_tmux_value():
    server = Mock()
    server.cmd.return_value.stdout = ["'{program}@{branch}'"]
    assert get_option(server, 'git_format', None) == '{program}@{branch}'


def test_program_with_path_name_style():
    assert program_with_path('claude', 'myrepo@main', Options()) == 'claude:myrepo@main'


def test_program_with_path_name_and_icon_style():
    options = Options(icon_style=IconStyle.NAME_AND_ICON, custom_icons={'claude': 'C'})
    assert program_with_path('claude', 'myrepo@main', options) == 'C claude myrepo@main'


def test_program_with_path_icon_only_style():
    options = Options(icon_style=IconStyle.ICON, custom_icons={'claude': 'C'})
    assert program_with_path('claude', 'myrepo@main', options) == 'C '
