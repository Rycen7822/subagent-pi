#!/usr/bin/env python3
"""Install Subagent Pi for Codex and/or Antigravity (AGY). Never edits Pi config or registers hooks."""
from __future__ import annotations
import argparse
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile

SOURCE=Path(__file__).resolve().parent.parent
sys.path.insert(0,str(SOURCE))
sys.path.insert(0,str(SOURCE/'scripts'))
from ship_manifest import ship_files
from subagent_pi import __version__, locks
from subagent_pi.common import IS_WINDOWS, MAX_WAIT_SECONDS, PROXY_ENV_KEYS, AgentError
from subagent_pi.common import atomic_json, atomic_write, state_home


def _check_daemon_stopped(home: Path):
    lock=home/'daemon.lock'
    if lock.exists():
        with lock.open('r+') as f:
            if not locks.try_lock(f.fileno()):
                raise RuntimeError('Daemon is running. Close agents and run subagent-pi daemon stop before upgrading.')


def _stage_payload(stage_dir: Path):
    for source in ship_files(SOURCE):
        target = stage_dir/'payload'/source.relative_to(SOURCE)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
    launcher=stage_dir/'payload/bin/subagent-pi'
    launcher.write_text('#!'+str(Path(sys.executable).resolve())+'\n'+launcher.read_text(encoding='utf-8').split('\n',1)[1],encoding='utf-8')


def _install_codex(args, home: Path) -> Path:
    destination=args.dest.expanduser().resolve()
    plugin=destination/'plugins/subagent-pi'
    destination.mkdir(parents=True,exist_ok=True)
    (destination/'plugins').mkdir(exist_ok=True)
    stage=Path(tempfile.mkdtemp(prefix='.subagent-pi-stage-',dir=destination))
    try:
        _stage_payload(stage)
        entry=str(plugin/'bin/subagent-pi')
        env={'PI_AGENTS_HOME':str(home)}
        node=shutil.which('node')
        if node: env['PI_AGENTS_NODE']=str(Path(node).resolve())
        if IS_WINDOWS: env['PYTHONUTF8']='1'
        server={'command':str(Path(sys.executable).resolve()),'args':[entry,'mcp'],'env':env,
                'env_vars':['XDG_RUNTIME_DIR','CODEX_HOME',*PROXY_ENV_KEYS],'tool_timeout_sec':MAX_WAIT_SECONDS + 30}
        portable={'$schema':'https://agent-plugins.org/schemas/1.0.0/mcp.schema.json','mcpServers':{'subagent-pi':{'type':'stdio','command':server['command'] if IS_WINDOWS else './bin/subagent-pi','args':server['args'] if IS_WINDOWS else ['mcp'],'env':server['env']}}}
        atomic_json(stage/'payload/mcp.json',portable)
        atomic_json(stage/'payload/.mcp.json',{'mcpServers':{'subagent-pi':server}})
        # Codex prefers the portable manifest, whose MCP schema has no timeout.
        # Select its native manifest so long waits use this server's own budget.
        (stage/'payload/plugin.json').unlink()
        backup=destination/'plugins/subagent-pi.previous'
        if backup.exists(): shutil.rmtree(backup)
        if plugin.exists(): plugin.rename(backup)
        try: (stage/'payload').rename(plugin)
        except BaseException:
            if backup.exists() and not plugin.exists(): backup.rename(plugin)
            raise
        os.chmod(plugin/'bin/subagent-pi',0o755)
    finally: shutil.rmtree(stage,ignore_errors=True)
    market=destination/'.agents/plugins/marketplace.json'
    atomic_json(market,{'name':'subagent-pi-local','interface':{'displayName':'Subagent Pi Local'},'plugins':[
        {'name':'subagent-pi','source':{'source':'local','path':'./plugins/subagent-pi'},
         'policy':{'installation':'AVAILABLE','authentication':'ON_INSTALL'},'category':'Productivity'}]})
    return plugin


def _install_agy(args, home: Path) -> Path:
    plugin=args.agy_dest.expanduser().resolve()
    plugin.parent.mkdir(parents=True,exist_ok=True)
    stage=Path(tempfile.mkdtemp(prefix='.subagent-pi-agy-stage-',dir=plugin.parent))
    backup=plugin.parent/f'.subagent-pi-backup-{os.getpid()}'
    try:
        _stage_payload(stage)
        payload=stage/'payload'
        entry=str(plugin/'bin/subagent-pi')
        env={'PI_AGENTS_HOME':str(home)}
        node=shutil.which('node')
        if node: env['PI_AGENTS_NODE']=str(Path(node).resolve())
        if IS_WINDOWS: env['PYTHONUTF8']='1'
        mcp_cfg={
            'mcpServers': {
                'pi': {
                    'command': str(Path(sys.executable).resolve()),
                    'args': [entry, 'mcp', '--host', 'agy'],
                    'env': env,
                    'timeoutSeconds': MAX_WAIT_SECONDS + 30,
                    'tools': {
                        'pi_wait_agent_background': {'background': 'always'}
                    },
                }
            }
        }
        atomic_json(payload/'mcp_config.json', mcp_cfg)
        # Promote native AGY manifest and prune Codex-only files so the installed
        # copy passes `agy plugin validate --strict` without shadowed-file warnings.
        agy_manifest=payload/'.antigravity-plugin/plugin.json'
        if agy_manifest.is_file():
            shutil.copy2(agy_manifest, payload/'plugin.json')
            shutil.rmtree(payload/'.antigravity-plugin', ignore_errors=True)
        for stray in ('.codex-plugin', '.mcp.json', 'mcp.json', 'AGENTS.md'):
            target=payload/stray
            if target.is_dir(): shutil.rmtree(target)
            elif target.exists(): target.unlink()
        if backup.exists(): shutil.rmtree(backup)
        if plugin.exists(): plugin.rename(backup)
        try: payload.rename(plugin)
        except BaseException:
            if backup.exists() and not plugin.exists(): backup.rename(plugin)
            raise
        if backup.exists(): shutil.rmtree(backup, ignore_errors=True)
        os.chmod(plugin/'bin/subagent-pi',0o755)
    finally: shutil.rmtree(stage,ignore_errors=True)
    return plugin


def _is_existing_subagent_cli(bin_dir: Path) -> bool:
    if IS_WINDOWS:
        ps=bin_dir/'subagent-pi.ps1'
        if not ps.is_file() or not (bin_dir/'subagent-pi.cmd').is_file():
            return False
        try:
            body=ps.read_text(encoding='utf-8-sig',errors='ignore')
        except OSError:
            return False
        return 'bin\\subagent-pi' in body or 'bin/subagent-pi' in body
    link=bin_dir/'subagent-pi'
    if not link.is_symlink():
        return False
    try:
        resolved=link.resolve()
    except OSError:
        return False
    return resolved.is_file() and resolved.name=='subagent-pi' and resolved.parent.name=='bin'


def _preflight_cli(args, cli_owner: Path) -> tuple[bool, Path]:
    bin_dir=args.bin_dir.expanduser().resolve()
    if IS_WINDOWS:
        link, ps = bin_dir/'subagent-pi.cmd', bin_dir/'subagent-pi.ps1'
        if (link.exists() or ps.exists()) and not args.force:
            if _is_existing_subagent_cli(bin_dir):
                return False, link
            raise RuntimeError(f'{link if link.exists() else ps} already exists; use --force to replace it')
        return True, link
    link=bin_dir/'subagent-pi'
    if link.exists() or link.is_symlink():
        same=link.is_symlink() and link.resolve()==(cli_owner/'bin/subagent-pi').resolve()
        if not same and not args.force:
            if _is_existing_subagent_cli(bin_dir):
                return False, link
            raise RuntimeError(f'{link} already exists. Refusing to replace it without --force.')
    return True, link


def _install_cli(args, plugin: Path) -> Path:
    entry=str(plugin/'bin/subagent-pi')
    bin_dir=args.bin_dir.expanduser().resolve(); bin_dir.mkdir(parents=True,exist_ok=True)
    if IS_WINDOWS:
        link=bin_dir/'subagent-pi.cmd'
        ps=bin_dir/'subagent-pi.ps1'
        quote=lambda value: "'"+str(value).replace("'","''")+"'"
        # ProcessStartInfo bypasses Windows PowerShell's lossy native-argument
        # binder. Quote each argument using the Windows CRT rules, including "".
        ps.write_text('\n'.join([
            '$start = New-Object System.Diagnostics.ProcessStartInfo',
            '$start.FileName = '+quote(Path(sys.executable).resolve()),
            '$start.Arguments = (@('+quote(entry)+') + $args | ForEach-Object {',
            r'''    '"' + ($_ -replace '(\\*)"', '$1$1\"' -replace '(\\+)$', '$1$1') + '"' ''',
            "}) -join ' '",
            # -File parses quotes differently from native programs. A .cmd
            # invocation already carries a native command line: preserve it.
            r'''if ([Environment]::CommandLine -match '(?s) -File "[^"\r\n]+subagent-pi\.ps1"(.*)$') {''',
            '    $start.Arguments = '+quote('"'+entry+'" ')+' + $Matches[1]',
            '}',
            '$start.UseShellExecute = $false',
            "$start.EnvironmentVariables['PYTHONUTF8'] = '1'",
            '$child = [System.Diagnostics.Process]::Start($start)',
            '$child.WaitForExit()',
            'exit $child.ExitCode', ''
        ]),encoding='utf-8-sig')
        link.write_text('@echo off\npowershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "%~dp0subagent-pi.ps1" %*\n',encoding='ascii')
        return link
    link=bin_dir/'subagent-pi'
    if link.exists() or link.is_symlink():
        link.unlink()
    link.symlink_to(plugin/'bin/subagent-pi')
    return link


def install(args):
    if not (sys.platform.startswith('linux') or IS_WINDOWS): raise RuntimeError('Linux/WSL2 or Windows is required')
    if sys.version_info<(3,11): raise RuntimeError('Python 3.11 or newer is required')
    home=args.state_home.expanduser().resolve() if args.state_home else state_home()
    want_codex=args.target in ('codex','both')
    want_agy=args.target in ('agy','both')
    codex_dest=args.dest.expanduser().resolve()
    codex_target=codex_dest/'plugins/subagent-pi'
    agy_target=args.agy_dest.expanduser().resolve()
    if want_codex:
        if codex_dest==SOURCE or codex_dest.is_relative_to(SOURCE):
            raise RuntimeError('Installation destination must be outside the source directory')
        if codex_target.exists() and not args.force:
            raise RuntimeError('Already installed. Drain the daemon and use --force for an explicit replacement.')
    if want_agy:
        if agy_target==SOURCE or agy_target.is_relative_to(SOURCE):
            raise RuntimeError('AGY installation destination must be outside the source directory')
        if agy_target.exists() and not args.force:
            raise RuntimeError(f'AGY plugin already installed at {agy_target}. Drain the daemon and use --force for an explicit replacement.')
    write_cli, existing_cli = _preflight_cli(args, codex_target if want_codex else agy_target)
    if args.force and ((want_codex and codex_target.exists()) or (want_agy and agy_target.exists())):
        _check_daemon_stopped(home)
    codex_plugin=_install_codex(args, home) if want_codex else None
    agy_plugin=_install_agy(args, home) if want_agy else None
    cli_owner=codex_plugin or agy_plugin
    assert cli_owner is not None
    link=_install_cli(args, cli_owner) if write_cli else existing_cli
    if args.pi:
        pi=Path(args.pi).expanduser().resolve()
        if not pi.is_file() or not os.access(pi,os.X_OK): raise RuntimeError(f'Pi executable is not executable: {pi}')
        config=home/'config.toml'
        if config.exists():
            print(f'Existing {config} preserved. Edit pi_command there to change the executable.')
        else: atomic_write(config,('pi_command = '+json.dumps([str(pi)])+'\n').encode())
    if codex_plugin:
        print(f'Installed Subagent Pi {__version__} (Codex): {codex_plugin}')
    if agy_plugin:
        print(f'Installed Subagent Pi {__version__} (AGY): {agy_plugin}')
    print(f'CLI: {link}')
    print(f'State: {home}')
    print('No hooks were installed. No ~/.pi, ~/.codex, or ~/.gemini/config/config.json files were edited directly.')
    if want_codex:
        destination=args.dest.expanduser().resolve()
        quote=lambda value: "'"+str(value).replace("'","''")+"'"
        if args.register:
            codex=shutil.which('codex')
            if not codex: raise RuntimeError('Files are installed, but codex was not found. Register the marketplace later.')
            from subagent_pi.executables import argv
            subprocess.run(argv(codex,'plugin','marketplace','add',str(destination)),check=True)
        else:
            print('Register with: codex plugin marketplace add '+(quote(destination) if IS_WINDOWS else shlex.quote(str(destination))))
        print('Next (Codex): open /plugins in Codex, install Subagent Pi from Subagent Pi Local, then start a new session.')
    if want_agy:
        print(f'Next (AGY): Antigravity discovers {agy_plugin} automatically; refresh MCP servers on upgrade. Optional auto-approve permission rule: mcp(subagent-pi_pi/*).')
    print('Add your bin directory to PATH: '+str(args.bin_dir.expanduser().resolve()))


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--target',choices=['codex','agy','both'],default='codex',help='Host target to install (codex, agy, or both; default codex)')
    p.add_argument('--dest',type=Path,default=Path.home()/'.local/share/subagent-pi-marketplace',help='Codex local marketplace destination')
    p.add_argument('--agy-dest',type=Path,default=Path.home()/'.gemini/config/plugins/subagent-pi',help='Antigravity plugin directory destination')
    p.add_argument('--bin-dir',type=Path,default=Path.home()/'.local/bin')
    p.add_argument('--state-home',type=Path)
    p.add_argument('--pi',help='Absolute path to an already installed Pi executable')
    p.add_argument('--register',action='store_true',help='Also call codex plugin marketplace add (when installing codex)')
    p.add_argument('--force',action='store_true',help='Explicitly replace an existing installation; refuses a live daemon')
    try: install(p.parse_args())
    except (OSError,RuntimeError,AgentError,subprocess.CalledProcessError) as e:
        print('Install error: '+str(e),file=sys.stderr); sys.exit(1)
if __name__=='__main__': main()
