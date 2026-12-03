import ast
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
ROOT=Path(__file__).resolve().parent.parent
sys.path.insert(0,str(ROOT))
from subagent_pi.common import AgentError, live_identity, crop
from subagent_pi.client import call_timeout, boot_budget
from subagent_pi import __version__
from unittest.mock import patch

class ClientTimeoutBudget(unittest.TestCase):
    """A slow-but-healthy boot must not be reported as a failed mutation: the
    client wait has to cover the daemon's own boot budget."""
    def test_boot_ops_cover_daemon_boot_budget(self):
        budget=boot_budget(None)                       # startup_timeout_seconds default 30
        self.assertGreaterEqual(call_timeout('spawn',{},None),budget)
        self.assertGreaterEqual(call_timeout('respawn',{},None),budget)
        self.assertGreaterEqual(call_timeout('close',{},None),budget)
        for op in ('soft_interrupt','message','followup','send'):
            self.assertGreaterEqual(call_timeout(op,{},None),budget)
        self.assertGreater(budget,45)                  # the old flat 45s was the bug
    def test_boot_timeout_ignores_model_inactivity_limit(self):
        self.assertEqual(call_timeout('spawn',{'idle_timeout_seconds':604800},None),
                         call_timeout('spawn',{},None))

    def test_spawn_exposes_inactivity_not_total_timeout(self):
        from subagent_pi.schema import validate_op
        from subagent_pi.cli import parser
        from subagent_pi.config import load_config
        validate_op('spawn',{'scope':'scope','request_id':'new','task':'long work','idle_timeout_seconds':60})
        with self.assertRaises(AgentError):
            validate_op('spawn',{'scope':'scope','request_id':'old','task':'long work','timeout_seconds':60})
        args=parser().parse_args(['spawn','--task','work','--idle-timeout-seconds','60'])
        self.assertEqual(args.idle_timeout_seconds,60)
        with tempfile.TemporaryDirectory() as path:
            home=Path(path)
            (home/'config.toml').write_text('default_run_timeout_seconds=900\n')
            config=load_config(home)
            self.assertEqual(config['default_idle_timeout_seconds'],900)
            self.assertNotIn('default_run_timeout_seconds',config)
    def test_wait_scales_with_its_own_timeout(self):
        from subagent_pi.common import DEFAULT_WAIT_SECONDS, MAX_WAIT_SECONDS
        self.assertEqual(call_timeout('wait',{},None),DEFAULT_WAIT_SECONDS+10)
        self.assertEqual(call_timeout('wait',{'timeout_seconds':MAX_WAIT_SECONDS},None),MAX_WAIT_SECONDS+10)
        self.assertGreater(call_timeout('wait',{'timeout_seconds':120},None),
                           call_timeout('wait',{'timeout_seconds':25},None))
        self.assertEqual(call_timeout('list',{},None),45)


    def test_wait_schema_and_cli_expose_seconds_only(self):
        from subagent_pi.schema import BY_NAME, validate_op
        from subagent_pi.cli import parser
        from subagent_pi.common import AgentError
        props=BY_NAME['pi_wait_agent']['inputSchema']['properties']
        self.assertNotIn('timeout_ms',props)
        self.assertEqual(props['mode'],{'type':'string','enum':['any','all'],'default':'any'})
        self.assertEqual((props['timeout_seconds']['default'],props['timeout_seconds']['maximum']),(600,3600))
        for seconds in (0,1,600,3600):
            validate_op('wait',{'scope':'scope','timeout_seconds':seconds})
        for args in ({'timeout_ms':600000},{'timeout_seconds':3601},{'timeout_seconds':-1},{'timeout_seconds':True}):
            with self.subTest(args=args),self.assertRaises(AgentError): validate_op('wait',{'scope':'scope',**args})
        self.assertEqual(parser().parse_args(['wait','--timeout-seconds','3600']).timeout_seconds,3600)
        self.assertIsNone(parser().parse_args(['wait']).timeout_seconds)
        self.assertEqual(parser().parse_args(['wait','--mode','all']).mode,'all')
        validate_op('wait',{'scope':'scope','mode':'all','timeout_seconds':0})

class PackageTests(unittest.TestCase):
    def test_manifest_structure_and_no_hooks(self):
        result=subprocess.run([sys.executable,str(ROOT/'scripts/validate_package.py')],capture_output=True,text=True)
        self.assertEqual(result.returncode,0,result.stderr)
    def test_real_local_install_and_portable_mcp_launcher(self):
        with tempfile.TemporaryDirectory(prefix='subagent-pi-install-') as tmp:
            base=Path(tmp); dest=base/'marketplace'; bins=base/'bin'; home=base/'state'
            cmd=[sys.executable,str(ROOT/'scripts/install.py'),'--dest',str(dest),'--bin-dir',str(bins),'--state-home',str(home)]
            r=subprocess.run(cmd,capture_output=True,text=True,timeout=20)
            self.assertEqual(r.returncode,0,r.stderr)
            plugin=dest/'plugins/subagent-pi'
            config=json.loads((plugin/'mcp.json').read_text())
            server=config['mcpServers']['subagent-pi']
            self.assertEqual(server['command'],'./bin/subagent-pi')
            self.assertEqual(server['args'],['mcp'])
            launcher=plugin/server['command']
            self.assertEqual(launcher.read_text().splitlines()[0],'#!'+str(Path(sys.executable).resolve()))
            legacy=json.loads((plugin/'.mcp.json').read_text())['mcpServers']['subagent-pi']
            self.assertEqual(legacy['command'],str(Path(sys.executable).resolve()))
            self.assertEqual(legacy['args'],[str(plugin/'bin/subagent-pi'),'mcp'])
            from subagent_pi.common import MAX_WAIT_SECONDS, PROXY_ENV_KEYS
            self.assertGreater(legacy['tool_timeout_sec'],call_timeout('wait',{'timeout_seconds':MAX_WAIT_SECONDS}))
            self.assertEqual(legacy['env_vars'],['XDG_RUNTIME_DIR','CODEX_HOME',*PROXY_ENV_KEYS])
            self.assertFalse((plugin/'plugin.json').exists())  # Native Codex manifest owns the timeout.
            self.assertTrue((plugin/'.codex-plugin/plugin.json').exists())
            self.assertEqual(server['env']['PI_AGENTS_HOME'],str(home))
            self.assertFalse((plugin/'hooks').exists())
            from scripts.ship_manifest import ship_files
            shipped={f.relative_to(ROOT) for f in ship_files(ROOT)}-{Path('plugin.json')}
            installed={f.relative_to(plugin) for f in plugin.rglob('*') if f.is_file()}
            self.assertEqual(installed,shipped)
            self.assertFalse((plugin/'node_modules').exists())
            self.assertFalse((plugin/'.work').exists())
            version=subprocess.run([str(launcher),'--version'],cwd=base,capture_output=True,text=True)
            self.assertEqual(version.returncode,0,version.stderr)
            self.assertEqual(version.stdout.strip(),__version__)
            r2=subprocess.run(cmd,capture_output=True,text=True,timeout=20)
            self.assertNotEqual(r2.returncode,0)
            self.assertIn('Already installed',r2.stderr)

    def test_agy_and_both_install_targets_and_node_mcp_launcher(self):
        with tempfile.TemporaryDirectory(prefix='subagent-pi-agy-install-') as tmp:
            base=Path(tmp); dest=base/'marketplace'; agy_root=base/'gemini-plugins'; agy_dest=agy_root/'subagent-pi'; bins=base/'bin'; home=base/'state'
            cmd=[sys.executable,str(ROOT/'scripts/install.py'),'--target','both','--dest',str(dest),'--agy-dest',str(agy_dest),'--bin-dir',str(bins),'--state-home',str(home)]
            r=subprocess.run(cmd,capture_output=True,text=True,timeout=20)
            self.assertEqual(r.returncode,0,r.stderr)
            manifest=json.loads((agy_dest/'plugin.json').read_text(encoding='utf-8'))
            self.assertEqual(manifest['name'],'subagent-pi')
            self.assertEqual(manifest['version'],__version__)
            self.assertTrue((agy_dest/manifest['logo']).is_file())
            self.assertFalse((agy_dest/'.antigravity-plugin').exists())
            self.assertFalse((agy_dest/'.codex-plugin').exists())
            self.assertFalse((agy_dest/'.mcp.json').exists())
            self.assertFalse((agy_dest/'mcp.json').exists())
            self.assertFalse((agy_dest/'AGENTS.md').exists())
            self.assertEqual(sorted(p.name for p in agy_root.iterdir()),['subagent-pi'])
            mcp_cfg=json.loads((agy_dest/'mcp_config.json').read_text(encoding='utf-8'))['mcpServers']['pi']
            self.assertEqual(mcp_cfg['command'],str(Path(sys.executable).resolve()))
            self.assertEqual(mcp_cfg['args'],[str(agy_dest/'bin/subagent-pi'),'mcp','--host','agy'])
            self.assertEqual(mcp_cfg['env']['PI_AGENTS_HOME'],str(home))
            from subagent_pi.common import MAX_WAIT_SECONDS
            self.assertGreaterEqual(mcp_cfg['timeoutSeconds'],MAX_WAIT_SECONDS+30)
            self.assertEqual(mcp_cfg['tools']['pi_wait_agent_background']['background'],'always')
            r_up=subprocess.run(cmd+['--force'],capture_output=True,text=True,timeout=20)
            self.assertEqual(r_up.returncode,0,r_up.stderr)
            self.assertEqual(sorted(p.name for p in agy_root.iterdir()),['subagent-pi'],
                             'stray backup directory in plugins root would be discovered as a duplicate AGY plugin')
            if shutil.which('node'):
                env={**os.environ,'PI_AGENTS_HOME':str(home),'PI_AGENTS_PYTHON':sys.executable}
                with subprocess.Popen(['node',str(ROOT/'scripts/mcp-launcher.mjs'),'--host','agy'],
                    stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,env=env) as proc:
                    proc.stdin.write(b'{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"test","version":"1"}}}\n')
                    proc.stdin.write(b'{"jsonrpc":"2.0","id":2,"method":"tools/list","params":{}}\n')
                    proc.stdin.flush(); proc.stdin.close()
                    init_reply=json.loads(proc.stdout.readline().decode('utf-8'))
                    list_reply=json.loads(proc.stdout.readline().decode('utf-8'))
                    proc.wait(timeout=10)
                self.assertEqual(init_reply['result']['serverInfo']['version'],__version__)
                names={t['name'] for t in list_reply['result']['tools']}
                self.assertEqual(len(names),10)
                self.assertIn('pi_wait_agent_background',names)
                self.assertIn('pi_wait_agent',names)

    def test_sequential_codex_then_agy_install_and_preflight_atomicity(self):
        with tempfile.TemporaryDirectory(prefix='subagent-pi-seq-') as tmp:
            base=Path(tmp); dest=base/'marketplace'; agy_dest=base/'gemini-plugins'/'subagent-pi'; bins=base/'bin'; home=base/'state'
            r1=subprocess.run([sys.executable,str(ROOT/'scripts/install.py'),'--target','codex','--dest',str(dest),'--bin-dir',str(bins),'--state-home',str(home)],
                              capture_output=True,text=True,timeout=20)
            self.assertEqual(r1.returncode,0,r1.stderr)
            r2=subprocess.run([sys.executable,str(ROOT/'scripts/install.py'),'--target','agy','--agy-dest',str(agy_dest),'--bin-dir',str(bins),'--state-home',str(home)],
                              capture_output=True,text=True,timeout=20)
            self.assertEqual(r2.returncode,0,r2.stderr)
            self.assertTrue((agy_dest/'mcp_config.json').is_file())
            if sys.platform != 'win32':
                self.assertEqual((bins/'subagent-pi').resolve(),(dest/'plugins/subagent-pi/bin/subagent-pi').resolve())
            bad_bins=base/'bad-bin'; bad_bins.mkdir()
            (bad_bins/('subagent-pi.cmd' if sys.platform=='win32' else 'subagent-pi')).write_text('unrelated\n')
            agy_fail=base/'gemini-plugins'/'should-not-exist'
            r3=subprocess.run([sys.executable,str(ROOT/'scripts/install.py'),'--target','agy','--agy-dest',str(agy_fail),'--bin-dir',str(bad_bins),'--state-home',str(home)],
                              capture_output=True,text=True,timeout=20)
            self.assertNotEqual(r3.returncode,0)
            self.assertFalse(agy_fail.exists(),'failed CLI preflight must not leave a partial AGY install')
    def test_pid_reuse_is_not_live_owner(self):
        with patch('subagent_pi.common.process_identity',return_value='boot:new-tick'):
            self.assertFalse(live_identity(123,'boot:old-tick'))
            self.assertTrue(live_identity(123,'boot:new-tick'))
        with patch('subagent_pi.common.process_identity',return_value='unknown'):
            self.assertIsNone(live_identity(123,'boot:old-tick'))
    def test_utf8_crop(self):
        self.assertEqual(crop('🙂字',4),'🙂')
        self.assertEqual(crop('🙂字',3),'')
    def test_skill_stays_small(self):
        content=(ROOT/'skills/subagent-pi/SKILL.md').read_text()
        self.assertLessEqual(len(content.splitlines()),35)
        self.assertIn('../../docs/',content)
        self.assertNotIn('spawn_agent schema',content)

class ShipManifest(unittest.TestCase):
    """The ZIP and the installed plugin must ship exactly one file set; local
    caches, drafts and private notes must not reach either."""
    def ship(self):
        sys.path.insert(0,str(ROOT/'scripts'))
        import ship_manifest
        return ship_manifest
    def test_local_and_generated_files_are_excluded(self):
        m=self.ship()
        strays=['.mypy_cache/cache.json','.ruff_cache/x.json','.cursor/notes/secret.md',
                'dist/junk.txt','x.egg-info/PKG-INFO','CLAUDE.md','scratch.local.md',
                'daemon.log','.work/note.md','subagent_pi/__pycache__/x.pyc','build/out.bin']
        for stray in strays:
            self.assertTrue(m.excluded(ROOT/stray,ROOT),f'{stray} would be shipped')
    def test_runtime_files_are_included(self):
        m=self.ship()
        for needed in ['subagent_pi/runtime.py','subagent_pi/worker.py','subagent_pi/views.py',
                       'subagent_pi/binding.py','runtime/pi-sdk.mjs','runtime/task-queue.mjs','bin/subagent-pi','extensions/codex-mcp-bridge.ts',
                       'subagent_pi/mcp_config.py','extensions/mcp/connection.ts','extensions/mcp/stdio.ts','extensions/mcp/http.ts',
                       'plugin.json','docs/architecture.md','skills/subagent-pi/SKILL.md',
                       '.github/workflows/ci.yml','scripts/ship_manifest.py']:
            self.assertFalse(m.excluded(ROOT/needed,ROOT),f'{needed} would be missing')
    def test_selection_is_deterministic_and_unique(self):
        m=self.ship()
        files=m.ship_files(ROOT)
        self.assertEqual(files,sorted(files,key=lambda path: path.relative_to(ROOT).parts))
        self.assertEqual(len(files),len(set(files)))
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            for name in ('assets/banner.gif','README.md','bin/entry'):
                path=root/name; path.parent.mkdir(parents=True,exist_ok=True); path.write_bytes(b'x')
            self.assertEqual([path.relative_to(root).as_posix() for path in m.ship_files(root)],
                             ['README.md','assets/banner.gif','bin/entry'])

class RuntimeModuleBoundaries(unittest.TestCase):
    """runtime.py orchestrates state; the process, binding and projection mechanics
    live in worker/binding/views. Re-absorbing them is how the module became a god
    object, so pin the direction of every dependency that matters."""
    def test_runtime_does_not_import_process_mechanics(self):
        src=(ROOT/'subagent_pi/runtime.py').read_text()
        for forbidden in ('import signal','import fcntl','os.pipe(','create_subprocess_exec',
                          'killpg','connect_read_pipe','atomic_json','run_in_executor'):
            self.assertNotIn(forbidden,src,f'runtime.py re-acquired {forbidden!r}')
    def test_mechanics_do_not_import_runtime(self):
        for module in ('worker','binding','views','parent'):
            tree=ast.parse((ROOT/f'subagent_pi/{module}.py').read_text())
            for node in ast.walk(tree):
                if isinstance(node,ast.Import):
                    self.assertFalse(any(a.name=='subagent_pi.runtime' for a in node.names),module)
                elif isinstance(node,ast.ImportFrom):
                    self.assertNotIn(node.module,('runtime','subagent_pi.runtime'),module)
                    if node.module in (None,'subagent_pi'):
                        self.assertFalse(any(a.name=='runtime' for a in node.names),module)
    def test_binding_works_without_runtime_or_worker(self):
        from subagent_pi.binding import ScopeBindings
        from subagent_pi.store import Store
        with tempfile.TemporaryDirectory() as path:
            store=Store(Path(path))
            store.execute('INSERT INTO scopes(id,cwd,label,created) VALUES(?,?,?,?)',('s',path,'test',0))
            binding=ScopeBindings(store,{'inheritance':{'enabled':False},'profiles':{}})
            binding.bind_scope_source('s',{}, {'env':{'PATH':'/bin','SECRET':'private'}})
            self.assertEqual(binding.child_env('s',{})['PATH'],'/bin')
            self.assertNotIn('SECRET',binding.child_env('s',{}))
            self.assertEqual(binding.inheritance_plan({'scope':'s'},{},1)['reason'],
                             'inheritance disabled by config')
            store.close()

class DevSetupStaging(unittest.TestCase):
    """scripts/dev-setup.mjs runs on every npm install/setup and stages Pi's type
    declarations for typecheck. It must survive its own previous output and must
    never delete a directory a symlink points at."""
    def setUp(self):
        if not shutil.which('node'): raise unittest.SkipTest('node not available')
        self.tmp=tempfile.TemporaryDirectory(prefix='dev-setup-'); self.root=Path(self.tmp.name)
        self.pi=self.root/'lib/node_modules/pi-coding-agent'
        (self.pi/'dist').mkdir(parents=True)
        (self.pi/'dist/index.d.ts').write_text('export declare const version: string;\n')
        cli=self.pi/'dist/cli.js'; cli.write_text('#!/usr/bin/env node\n'); cli.chmod(0o755)
        (self.pi/'node_modules/typebox').mkdir(parents=True)
        (self.pi/'node_modules/typebox/index.d.ts').write_text('export type T = 1;\n')
        (self.pi/'node_modules/typebox/package.json').write_text('{"name":"typebox"}')
        (self.pi/'node_modules/@types/node').mkdir(parents=True)
        (self.pi/'node_modules/@types/node/index.d.ts').write_text('declare const nodeMarker: 1;\n')
        (self.pi/'node_modules/@types/node/package.json').write_text('{"name":"@types/node"}')
        self.bin=self.root/'bin'; self.bin.mkdir()
        (self.bin/'pi').symlink_to(cli)          # the executable symlink must resolve into the dist tree
        self.cwd=self.root/'project'; (self.cwd/'node_modules/@types').mkdir(parents=True)
    def tearDown(self): self.tmp.cleanup()
    def setup_script(self):
        env={**os.environ,'PATH':str(self.bin)+os.pathsep+os.environ.get('PATH','')}
        return subprocess.run(['node',str(ROOT/'scripts/dev-setup.mjs')],cwd=self.cwd,env=env,
            capture_output=True,text=True,timeout=120)
    def test_repeated_runs_replace_stale_directories_and_refresh_types(self):
        first=self.setup_script()
        self.assertEqual(first.returncode,0,first.stderr)
        staged=self.cwd/'node_modules/@types/node/index.d.ts'
        self.assertTrue(staged.is_file())
        (self.pi/'dist/index.d.ts').write_text('export declare const version: "refreshed";\n')
        second=self.setup_script()
        self.assertEqual(second.returncode,0,second.stderr)
        self.assertIn('refreshed',(self.cwd/'node_modules/pi-host/dist/index.d.ts').read_text())
        self.assertTrue((self.cwd/'node_modules/pi-host/node_modules/typebox/index.d.ts').is_file())
        self.assertIn('staged Pi types from',second.stdout)
    def test_hoisted_dependencies_are_resolved_from_pi(self):
        shared=self.pi.parent
        (shared/'@types').mkdir()
        shutil.move(str(self.pi/'node_modules/typebox'),str(shared/'typebox'))
        shutil.move(str(self.pi/'node_modules/@types/node'),str(shared/'@types/node'))
        done=self.setup_script()
        self.assertEqual(done.returncode,0,done.stderr)
        self.assertEqual((self.cwd/'node_modules/pi-host/node_modules/typebox/index.d.ts').read_text(),
                         'export type T = 1;\n')
        self.assertEqual((self.cwd/'node_modules/@types/node/index.d.ts').read_text(),
                         'declare const nodeMarker: 1;\n')
    def test_symlinked_targets_are_unlinked_not_deleted(self):
        outside=self.root/'outside'; (outside/'keep').mkdir(parents=True)
        (outside/'keep/data.txt').write_text('must survive\n')
        (self.cwd/'node_modules/@types/node').symlink_to(outside)
        (self.cwd/'node_modules/pi-host').symlink_to(outside)
        for run in range(2):
            done=self.setup_script()
            self.assertEqual(done.returncode,0,f'run {run+1}: {done.stderr}')
        self.assertTrue((outside/'keep/data.txt').is_file(),'setup deleted the directory a symlink pointed at')
        self.assertFalse((self.cwd/'node_modules/@types/node').is_symlink())
        self.assertTrue((self.cwd/'node_modules/@types/node/index.d.ts').is_file())


class SdkTransport(unittest.TestCase):
    def test_task_ownership_contract(self):
        if not shutil.which('node'): self.skipTest('Node.js not installed')
        done=subprocess.run(['node','--test',str(ROOT/'tests/task-queue.test.mjs'),str(ROOT/'tests/protocol-output.test.mjs')],capture_output=True,text=True)
        self.assertEqual(done.returncode,0,done.stdout+done.stderr)

    def test_stock_pi_command_resolves_only_to_plugin_files(self):
        from subagent_pi.worker import managed_command
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); (root/'dist/bundle').mkdir(parents=True)
            manifest=root/'package.json'; manifest.write_text('{"name":"@earendil-works/pi-coding-agent","version":"1.7.0"}')
            cli=root/'dist/bundle/cli.js'; cli.write_text('unchanged cli')
            sdk=root/'dist/index.js'; sdk.write_text('unchanged sdk')
            before={p:p.read_bytes() for p in (manifest,cli,sdk)}
            with patch('shutil.which',return_value='/usr/bin/node'):
                argv=managed_command([str(cli),'--mode','rpc'])
            self.assertEqual(argv[1:],[str(ROOT/'runtime/pi-sdk.mjs'),str(sdk),'--mode','rpc'])
            self.assertEqual({p:p.read_bytes() for p in before},before)

    def test_stock_pi_command_rejects_old_or_unknown_sdk_versions(self):
        from subagent_pi.worker import managed_command
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); (root/'dist/bundle').mkdir(parents=True)
            manifest=root/'package.json'
            cli=root/'dist/bundle/cli.js'; cli.write_text('unchanged cli')
            sdk=root/'dist/index.js'; sdk.write_text('unchanged sdk')
            for version in ('0.99.1', '1.4.0', '1.6.9', None, 'unknown'):
                with self.subTest(version=version):
                    manifest.write_text(json.dumps({'name':'@earendil-works/pi-coding-agent','version':version}))
                    with self.assertRaises(AgentError) as error:
                        managed_command([str(cli),'--mode','rpc'])
                    self.assertEqual(error.exception.code,'unsupported_pi_version')
                    self.assertIn('1.7.0',error.exception.message)
            for version in ('1.7.0', '1.8.0', '2.0.0'):
                with self.subTest(version=version), patch('shutil.which',return_value='/usr/bin/node'):
                    manifest.write_text(json.dumps({'name':'@earendil-works/pi-coding-agent','version':version}))
                    self.assertEqual(managed_command([str(cli),'--mode','rpc'])[2],str(sdk))

    def test_cli_models_reads_pi_enabled_models_with_project_override(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            agent_dir=root/'agent'; agent_dir.mkdir()
            project=root/'proj'; (project/'.pi').mkdir(parents=True)
            (agent_dir/'settings.json').write_text(json.dumps({
                'defaultProvider':'openai','defaultModel':'gpt-6.2-mini','defaultThinkingLevel':'high',
                'enabledModels':['openai/gpt-6.2-*','kimi-coding/*']}))
            env={**os.environ,'PI_CODING_AGENT_DIR':str(agent_dir)}
            def run_models():
                out=subprocess.run([sys.executable,str(ROOT/'bin/subagent-pi'),'models','--cwd',str(project)],
                                   capture_output=True,text=True,env=env)
                self.assertEqual(out.returncode,0,out.stderr)
                return json.loads(out.stdout)
            data=run_models()
            self.assertEqual(data['enabled_models'],['openai/gpt-6.2-*','kimi-coding/*'])
            self.assertEqual((data['default_provider'],data['default_model'],data['default_thinking']),
                             ('openai','gpt-6.2-mini','high'))
            (project/'.pi/settings.json').write_text(json.dumps({'enabledModels':['anthropic/claude-*']}))
            self.assertEqual(run_models()['enabled_models'],['anthropic/claude-*'])

    def test_linux_state_home_defaults_to_dot_subagent_pi(self):
        from subagent_pi.common import state_home
        with tempfile.TemporaryDirectory() as tmp:
            fake_home=Path(tmp)
            env={k:v for k,v in os.environ.items() if k not in ('PI_AGENTS_HOME','XDG_STATE_HOME')}
            with patch.dict(os.environ,env,clear=True), patch.object(Path,'home',return_value=fake_home), patch('subagent_pi.common.IS_WINDOWS',False):
                self.assertEqual(state_home(),(fake_home/'.subagent-pi').resolve())
                override=fake_home/'custom-home'
                with patch.dict(os.environ,{'PI_AGENTS_HOME':str(override)}):
                    self.assertEqual(state_home(),override.resolve())

    def test_resolve_node_prefers_explicit_and_scope_path_over_daemon_path(self):
        from subagent_pi.worker import resolve_node
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            node_name='node.exe' if sys.platform=='win32' else 'node'
            pi_dir=root/'pi-bin'; pi_dir.mkdir()
            pi_bin=pi_dir/'pi'; pi_bin.write_text('#!/bin/sh\n'); pi_bin.chmod(0o755)
            scope_dir=root/'scope-node'; scope_dir.mkdir()
            scope_node=scope_dir/node_name; scope_node.write_text('#!/bin/sh\n'); scope_node.chmod(0o755)
            explicit_dir=root/'explicit-node'; explicit_dir.mkdir()
            explicit_node=explicit_dir/node_name; explicit_node.write_text('#!/bin/sh\n'); explicit_node.chmod(0o755)
            clean_env={k:v for k,v in os.environ.items() if k not in ('PI_AGENTS_NODE','XDG_DATA_HOME')}
            clean_env['XDG_DATA_HOME']=str(root/'empty-xdg')
            with patch.dict(os.environ,clean_env,clear=True):
                self.assertEqual(Path(resolve_node(pi_bin,path_env=str(scope_dir))).resolve(),scope_node.resolve())
                self.assertEqual(Path(resolve_node(pi_bin,path_env=str(scope_dir),configured_node=str(explicit_node))).resolve(),
                                 explicit_node.resolve())
                with patch.dict(os.environ,{'PI_AGENTS_NODE':str(explicit_node)}):
                    self.assertEqual(Path(resolve_node(pi_bin,path_env=str(scope_dir))).resolve(),explicit_node.resolve())
