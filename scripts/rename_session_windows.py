#!/usr/bin/env python3
# /// script
# requires-python = ">=3.7"
# dependencies = [
#     "libtmux",
# ]
# ///

import logging
import logging.config
import tempfile
import subprocess
import os
import re
from pathlib import Path
from typing import Any, Iterator, List, Optional, Tuple
from enum import Enum
from dataclasses import dataclass, field
from argparse import ArgumentParser
from contextlib import contextmanager

from libtmux.server import Server
from libtmux.session import Session
from libtmux.pane import Pane as TmuxPane

from path_utils import get_exclusive_paths, Pane

OPTIONS_PREFIX = '@tmux_window_name_'
HOOK_INDEX = 8921
HOME_DIR = os.path.expanduser('~')
USR_BIN_REMOVER = (r'^(/usr)?/bin/(.+)', r'\g<2>')

DEFAULT_PROGRAM_ICONS = {
    'nvim': '',  # nf-dev-vim
    'vim': '',  # nf-dev-vim
    'vi': '',  # nf-dev-vim
    'git': '',  # nf-dev-git
    'python': '',  # nf-dev-python
    'node': '',  # nf-dev-nodejs
    'npm': '',  # nf-dev-nodejs
    'yarn': '',  # nf-dev-nodejs
    'docker': '',  # nf-dev-docker
    'kubectl': '',  # nf-dev-kubernetes
    'go': '',  # nf-dev-go
    'rust': '',  # nf-dev-rust
    'cargo': '',  # nf-dev-rust
    'php': '',  # nf-dev-php
    'ruby': '',  # nf-dev-ruby
    'java': '',  # nf-dev-java
    'mvn': '',  # nf-dev-java
    'gradle': '',  # nf-dev-java
    'bash': '',  # nf-dev-terminal
    'zsh': '',  # nf-dev-terminal
    'fish': '',  # nf-dev-terminal
    'sh': '',  # nf-dev-terminal
}


def get_option(server: Server, option: str, default: Any) -> Any:
    out = server.cmd('show-option', '-gv', f'{OPTIONS_PREFIX}{option}').stdout
    if len(out) == 0:
        return default

    # A bare (unquoted) string option is returned as is: eval fails on it, e.g. `{program}:{repo}`
    if option in ('icon_style', 'git_format') and out[0] and not (out[0].startswith("'") or out[0].startswith('"')):
        return out[0]  # Return the raw string value

    try:
        return eval(out[0])
    except NameError:
        # If eval fails due to NameError, return the raw string
        return out[0]


def set_option(server: Server, option: str, val: str):
    server.cmd('set-option', '-g', f'{OPTIONS_PREFIX}{option}', val)


def get_window_option(server: Server, window_id: Optional[str], option: str, default: Any) -> Any:
    return get_window_tmux_option(server, window_id, f'{OPTIONS_PREFIX}{option}', default, do_eval=True)


def get_window_tmux_option(
    server: Server, window_id: Optional[str], option: str, default: Any, do_eval: bool = False
) -> Any:
    arguments = ['show-option', '-wqv']

    if window_id is not None:
        arguments.append('-t')
        arguments.append(window_id)

    arguments.append(option)
    out = server.cmd(*arguments).stdout

    if len(out) == 0:
        return default

    if do_eval:
        return eval(out[0])

    return out[0]


def set_window_tmux_option(server: Server, window_id: Optional[str], option: str, value: str) -> Any:
    arguments = ['set-option', '-wq']
    if window_id is not None:
        arguments.append('-t')
        arguments.append(window_id)

    arguments.append(option)
    arguments.append(value)

    server.cmd(*arguments)


def post_restore(server: Server):
    # Re enable tmux-window-name if `automatic-rename` is on
    for window in server.windows:
        if get_window_tmux_option(server, window.window_id, 'automatic-rename', 'on') == 'on':
            set_window_tmux_option(server, window.window_id, f'{OPTIONS_PREFIX}enabled', '1')
        else:
            set_window_tmux_option(server, window.window_id, f'{OPTIONS_PREFIX}enabled', '0')

    # Enable rename hook to enable tmux-window-name on later windows
    enable_user_rename_hook(server)


def enable_user_rename_hook(server: Server):
    """
    The hook:
        if window has name:
            set @tmux_window_name_enabled to 1
        else:
            set @tmux_window_name_enabled to 0

    @tmux_window_name_enabled (window option):
        Indicator if we should rename the window or not
    """
    current_file = Path(__file__).absolute()
    launcher = os.environ.get('TMUX_WINDOW_NAME_LAUNCHER', '').strip()
    invocation = f'{launcher} {current_file}' if launcher else str(current_file)
    server.cmd(
        'set-hook',
        '-g',
        f'after-rename-window[{HOOK_INDEX}]',
        f'if-shell "[ #{{n:window_name}} -gt 0 ]" "set -w @tmux_window_name_enabled 0" "set -w @tmux_window_name_enabled 1; run-shell \\"{invocation}\\""',
    )


def disable_user_rename_hook(server: Server):
    server.cmd('set-hook', '-ug', f'after-rename-window[{HOOK_INDEX}]')


@contextmanager
def tmux_guard(server: Server) -> Iterator[bool]:
    already_running = bool(get_option(server, 'running', 0))

    try:
        if not already_running:
            set_option(server, 'running', '1')
            disable_user_rename_hook(server)

        yield already_running
    finally:
        if not already_running:
            enable_user_rename_hook(server)
            set_option(server, 'running', '0')


class IconStyle(str, Enum):
    NAME = 'name'
    ICON = 'icon'
    NAME_AND_ICON = 'name_and_icon'
    DIR_AND_ICON = 'dir_and_icon'


@dataclass
class Options:
    shells: List[str] = field(default_factory=lambda: ['bash', 'fish', 'sh', 'zsh'])
    dir_programs: List[str] = field(default_factory=lambda: ['nvim', 'vim', 'vi', 'git'])
    git_programs: List[str] = field(default_factory=lambda: [])
    git_format: Optional[str] = None  # placeholders: {program} {repo} {branch}; None is `program:repo@branch`
    ignored_programs: List[str] = field(default_factory=lambda: [])
    ignore_program_diffs: bool = False
    max_name_len: int = 20
    use_tilde: bool = False
    icon_style: IconStyle = IconStyle.NAME
    custom_icons: dict = field(default_factory=lambda: {})  # User-defined program icons
    substitute_sets: List[Tuple] = field(
        default_factory=lambda: [
            (r'.+ipython([32])', r'ipython\g<1>'),
            USR_BIN_REMOVER,
            (r'(bash) (.+)/(.+[ $])(.+)', r'\g<3>\g<4>'),
            (r'.+poetry shell', 'poetry'),
        ]
    )
    dir_substitute_sets: List[Tuple] = field(default_factory=lambda: [])
    show_program_args: bool = True
    log_level: str = 'WARNING'

    @staticmethod
    def from_options(server: Server):
        fields = Options.__dataclass_fields__

        def default_field_value(f: field):
            if callable(f.default_factory):
                return f.default_factory()
            return f.default

        fields_values = {
            field.name: get_option(server, field.name, default_field_value(field)) for field in fields.values()
        }

        # Convert icon_style from string to enum if it's a string
        if 'icon_style' in fields_values and isinstance(fields_values['icon_style'], str):
            try:
                fields_values['icon_style'] = IconStyle(fields_values['icon_style'])
            except ValueError:
                # Use default if the value is invalid
                fields_values['icon_style'] = IconStyle.NAME

        return Options(**fields_values)


def get_program_icon(program_name: str, options: Options) -> str:
    """Get the nerd font icon for a program name."""
    # Remove any path components and arguments
    base_name = program_name.split()[0].split('/')[-1]
    # If the name contains a colon, use the part before it
    if ':' in base_name:
        base_name = base_name.split(':')[0]

    # First check custom icons, then fall back to built-in icons
    icon = options.custom_icons.get(base_name) or DEFAULT_PROGRAM_ICONS.get(base_name, '')

    # Decode Unicode escape sequences if present
    if icon.startswith('\\u'):
        icon = icon.encode('utf-8').decode('unicode-escape')
    logging.debug(f'Getting icon for program {program_name} (base_name: {base_name}) -> {icon!r}')
    return icon


@dataclass
class StyleResult:
    icon_set: bool = False
    only_icon: bool = False


def apply_icon_if_in_style(program_name: str, options: Options) -> Tuple[str, StyleResult]:
    if options.icon_style in [IconStyle.ICON, IconStyle.NAME_AND_ICON, IconStyle.DIR_AND_ICON]:
        icon = get_program_icon(program_name, options)

        if icon:
            only_icon = False
            if options.icon_style == IconStyle.ICON:
                new_name = f'{icon}'
                only_icon = True
            elif options.icon_style == IconStyle.NAME_AND_ICON:
                new_name = f'{icon} {program_name}'
            elif options.icon_style == IconStyle.DIR_AND_ICON:
                new_name = f'{icon}'

            logging.debug(f'Applied icon {icon} to name, {program_name}. New name: {new_name}')
            return new_name, StyleResult(True, only_icon)

    return program_name, StyleResult(False, False)


def parse_shell_command(shell_cmd: List[bytes]) -> Optional[str]:
    # Only shell
    if len(shell_cmd) == 1:
        return None

    shell_cmd_str = [x.decode() for x in shell_cmd]
    # Get base filename
    shell_cmd_str[1] = Path(shell_cmd_str[1]).name
    return ' '.join(shell_cmd_str[1:])


def strip_program_name(program: List[bytes]) -> str:
    # login shells show as `-zsh`
    return re.sub(USR_BIN_REMOVER[0], USR_BIN_REMOVER[1], program[0].decode().lstrip('-'))


def program_text(program: List[bytes], options: Options) -> str:
    return b' '.join(program if options.show_program_args else program[:1]).decode()


def get_current_program(running_programs: List[bytes], pane: TmuxPane, options: Options) -> Optional[str]:
    """running_programs: `ps -A -opid,ppid,command` lines without the header"""
    if pane.pane_pid is None:
        raise ValueError(f'Pane id is none, pane: {pane}')

    pane_pid = int(pane.pane_pid)
    processes = [line.split() for line in running_programs]
    logging.debug(f"searching for active pane's program with pane_pid={pane_pid}")

    # `new-window <cmd>`: the shell execs the command, so the pane process itself is the program
    own = next((p[2:] for p in processes if int(p[0]) == pane_pid), None)
    if own is not None and strip_program_name(own) not in options.shells:
        logging.debug(f'pane process is the program: {own}')
        return None if strip_program_name(own) in options.ignored_programs else program_text(own, options)

    return get_child_program([p[2:] for p in processes if int(p[1]) == pane_pid], options)


def get_child_program(children: List[List[bytes]], options: Options) -> Optional[str]:
    for program in children:
        program_name_stripped = strip_program_name(program)
        logging.debug(f'program={program} program_name_stripped={program_name_stripped}')

        if len(program) > 1 and 'scripts/rename_session_windows.py' in program[1].decode():
            logging.debug(f'skipping {program[1]}, its the script')
            continue

        if program_name_stripped in options.ignored_programs:
            logging.debug(f'skipping {program_name_stripped}, its ignored')
            continue

        # Ignore shells
        if program_name_stripped in options.shells:
            shell_program = parse_shell_command(program)
            logging.debug(f'its a shell, parsed shell program {shell_program}')
            return shell_program

        return program_text(program, options)

    return None


def get_program_if_dir(program_line: str, dir_programs: List[str]) -> Optional[str]:
    program = program_line.split()

    for p in dir_programs:
        if p == program[0] or p == Path(program[0]).name:
            program[0] = p
            return ' '.join(program)
        for word in program[1:]:
            if word == p or word.endswith('/' + p):
                return p

    return None


def program_with_path(program: str, path: str, options: Options) -> str:
    program, style = substitute_name(program, options.substitute_sets, options, True)
    return f'{program}{" " if style.icon_set else ":"}{"" if style.only_icon else path}'


def git_label(path: str) -> Optional[Tuple[str, str]]:
    """`(repo, branch)` of the git repo at path (short sha when detached), None outside a repo"""
    try:
        out = subprocess.run(
            # full sha first: --abbrev-ref sticks to later revs, and --short allows only one rev
            ['git', '-C', os.path.expanduser(path), 'rev-parse', '--path-format=absolute']
            + ['--git-common-dir', 'HEAD', '--abbrev-ref', 'HEAD'],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
    except (OSError, subprocess.CalledProcessError):
        return None

    common_dir, sha, branch = out.splitlines()
    common = Path(common_dir)
    # worktrees share the common dir of the main repo; bare repos are `name.git`
    repo = common.parent.name if common.name == '.git' else re.sub(r'\.git$', '', common.name)
    return repo, sha[:7] if branch == 'HEAD' else branch


def git_program_name(program_line: str, path: Optional[str], options: Options) -> Optional[str]:
    program = get_program_if_dir(program_line, options.git_programs)
    if program is None or path is None:
        return None

    label = git_label(path)
    if label is None:
        return None

    repo, branch = label
    # drop args: `codex resume` -> `codex`
    program = program.split()[0]
    if options.git_format is not None:
        styled, _ = substitute_name(program, options.substitute_sets, options, True)
        try:
            return options.git_format.format(program=styled, repo=repo, branch=branch)
        except (KeyError, IndexError, ValueError) as e:
            logging.warning(f'bad git_format {options.git_format!r} ({e!r}), using the default')

    return program_with_path(program, f'{repo}@{branch}', options)


def get_session_active_panes(session: Session) -> List[TmuxPane]:
    session_windows_ids = [window.window_id for window in session.windows]

    return [p for p in session.server.panes if p.pane_active == '1' and p.window_id in session_windows_ids]


def rename_window(server: Server, window_id: str, window_name: str, max_name_len: int, options: Options):
    logging.debug(f'renaming window_id={window_id} to window_name={window_name}')

    window_name = window_name[:max_name_len]
    logging.debug(f'shortened name window_name={window_name}')

    server.cmd('rename-window', '-t', window_id, window_name)
    set_window_tmux_option(
        server, window_id, 'automatic-rename-format', window_name
    )  # Setting format the window name itself to make automatic-rename rename to to the same name
    set_window_tmux_option(
        server, window_id, 'automatic-rename', 'on'
    )  # Turn on automatic-rename to make resurrect remeber the option


def get_panes_programs(session: Session, options: Options) -> List[Pane]:
    session_active_panes = get_session_active_panes(session)
    try:
        # -A, not -a: -a hides session leaders, and the pane process is one
        output_bytes = subprocess.check_output(['ps', '-A', '-opid,ppid,command'])
        all_lines_bytes = output_bytes.splitlines()[1:]
        running_programs = [line for line in all_lines_bytes if b'<defunct>' not in line]
        logging.debug(f'running_programs={running_programs}')
    # can occur if ps has empty output
    except subprocess.CalledProcessError:
        logging.warning('nothing returned from `ps -A -opid,ppid,command`')
        running_programs = []

    return [Pane(p, get_current_program(running_programs, p, options)) for p in session_active_panes]


def rename_windows(server: Server, options: Options):
    with tmux_guard(server) as already_running:
        if already_running:
            return

        current_session = get_current_session(server)

        panes_programs = get_panes_programs(current_session, options)
        panes_programs = [fix_pane_path(p, options) for p in panes_programs]
        panes_with_programs = [p for p in panes_programs if p.program is not None]
        panes_with_dir = [p for p in panes_programs if p.program is None]

        logging.debug(f'panes_with_programs={panes_with_programs}')
        logging.debug(f'panes_with_dir={panes_with_dir}')

        for pane in panes_with_programs:
            enabled_in_window = get_window_option(server, pane.info.window_id, 'enabled', 1)
            if not enabled_in_window:
                logging.debug(f'tmux winodw isnt enabled in {pane.info.window_id}')
                continue

            git_name = git_program_name(str(pane.program), pane.info.pane_current_path, options)
            if git_name is not None:
                rename_window(server, str(pane.info.window_id), git_name, options.max_name_len, options)
                continue

            # outside a repo, git programs show the dir like dir programs
            program_name = get_program_if_dir(str(pane.program), options.dir_programs + options.git_programs)
            if program_name is not None:
                logging.debug(f'program is a dir program, program:{str(pane.program)}')
                pane.program = program_name
                panes_with_dir.append(pane)
                continue

            logging.debug(f'processing program without dir: {str(pane.program)}')
            pane.program, _ = substitute_name(str(pane.program), options.substitute_sets, options, True)
            rename_window(server, str(pane.info.window_id), pane.program, options.max_name_len, options)

        exclusive_paths = get_exclusive_paths(panes_with_dir, options.ignore_program_diffs)
        logging.debug(
            f'get_exclusive_paths result, input: panes_with_dir={panes_with_dir}, output: exclusive_paths={exclusive_paths}'
        )

        for p, display_path in exclusive_paths:
            enabled_in_window = get_window_option(server, p.info.window_id, 'enabled', 1)
            if not enabled_in_window:
                logging.debug(f'tmux winodw isnt enabled in {p.info.window_id}')
                continue

            logging.debug(f'processing exclusive_path: display_path={display_path} p.program={p.program}')
            display_path, _ = substitute_name(str(display_path), options.dir_substitute_sets, options, False)
            if p.program is not None:
                display_path = program_with_path(p.program, display_path, options)

            rename_window(server, str(p.info.window_id), str(display_path), options.max_name_len, options)


# Fix pane path according to the options
def fix_pane_path(pane: Pane, options: Options) -> Pane:
    path = pane.info.pane_current_path
    if path is None:
        return pane

    if options.use_tilde:
        path = path.replace(HOME_DIR, '~')
        logging.debug(f'replaced tilde with HOME_DIR={HOME_DIR}: path={path}')

    pane.info.pane_current_path = path
    return pane


def get_current_session(server: Server) -> Session:
    session_id = server.cmd('display-message', '-p', '#{session_id}').stdout[0]
    return Session(server, session_id=session_id)


def substitute_name(
    name: str, substitute_sets: List[Tuple], options: Options, apply_icon: bool
) -> Tuple[str, StyleResult]:
    logging.debug(f'substituting {name}')
    for pattern, replacement in substitute_sets:
        name = re.sub(pattern, replacement, name)
        logging.debug(f'after pattern={pattern} replacement={replacement}: {name}')

    if apply_icon:
        return apply_icon_if_in_style(name, options)

    return name, StyleResult()


def print_programs(server: Server, options: Options):
    current_session = get_current_session(server)

    panes_programs = get_panes_programs(current_session, options)

    for pane in panes_programs:
        if pane.program:
            program_name, _ = substitute_name(pane.program, options.substitute_sets, options, True)
            print(f'{pane.program} -> {program_name}')


def main():
    server = Server()

    parser = ArgumentParser('rename_session_windows.py')
    parser.add_argument('--print_programs', action='store_true', help='Prints full name of the programs in the session')
    parser.add_argument('--enable_rename_hook', action='store_true', help='Enables rename hook, for internal use')
    parser.add_argument('--disable_rename_hook', action='store_true', help='Enables rename hook, for internal use')
    parser.add_argument(
        '--post_restore',
        action='store_true',
        help='Restore tmux enabled option from automatic-rename, for internal use, enables rename hook too',
    )

    args = parser.parse_args()
    options = Options.from_options(server)

    # Clear loggers from other modules
    logging.config.dictConfig(
        {
            'version': 1,
            'disable_existing_loggers': True,
        }
    )

    log_level = logging._nameToLevel.get(options.log_level, logging.WARNING)
    log_file = os.path.join(tempfile.gettempdir(), 'tmux-window-name')
    logging.basicConfig(
        level=log_level, filename=log_file, format='%(levelname)s - %(filename)s:%(lineno)d %(funcName)s() %(message)s'
    )
    logging.debug(f'Args: {args}')
    logging.debug(f'Options: {options}')

    if args.print_programs:
        print_programs(server, options)
    elif args.enable_rename_hook:
        enable_user_rename_hook(server)
    elif args.disable_rename_hook:
        disable_user_rename_hook(server)
    elif args.post_restore:
        post_restore(server)
    else:
        rename_windows(server, options)


if __name__ == '__main__':
    main()
