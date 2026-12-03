#!/usr/bin/env python3
"""Local structural checks. Not a substitute for Codex or AGY host installation tests."""
import json
from pathlib import Path
import sys
root=Path(__file__).resolve().parent.parent
sys.path.insert(0,str(root))
from subagent_pi.common import MAX_WAIT_SECONDS
from subagent_pi.schema import TOOLS, AGY_EXTRA_TOOLS, tools_for_host
from subagent_pi import __version__

portable=json.loads((root/'plugin.json').read_text(encoding='utf-8'))
legacy=json.loads((root/'.codex-plugin/plugin.json').read_text(encoding='utf-8'))
agy=json.loads((root/'.antigravity-plugin/plugin.json').read_text(encoding='utf-8'))
assert portable['name']==legacy['name']==agy['name']=='subagent-pi'
assert portable['version']==legacy['version']==agy['version']==__version__
# Every declared version must agree: an installed copy reports the CLI version, so
# a stale bridge or pyproject version would make the plugin lie about itself.
assert f'version = "{__version__}"' in (root/'pyproject.toml').read_text(encoding='utf-8'), 'pyproject version is stale'
assert f'version: "{__version__}"' in (root/'extensions/mcp/connection.ts').read_text(encoding='utf-8'), 'bridge clientInfo version is stale'
assert portable['$schema'].endswith('/plugin.schema.json')
assert agy['$schema'].endswith('/v1/plugin.json')
assert agy.get('logo') and (root/agy['logo']).is_file() and Path(agy['logo']).suffix in {'.svg','.png','.jpg','.jpeg','.webp'}
prompts=agy.get('suggestedPrompts',[])
assert isinstance(prompts,list) and 1 <= len(prompts) <= 3 and all(isinstance(p,str) and p.strip() for p in prompts)
assert 'hooks' not in portable.get('extensions',{}).get('com.openai',{})
assert not (root/'hooks').exists() and not (root/'hooks.json').exists()
for filename in ('mcp.json','.mcp.json'):
    servers=json.loads((root/filename).read_text(encoding='utf-8'))['mcpServers']
    assert list(servers)==['subagent-pi']
    assert servers['subagent-pi']['command']
    assert servers['subagent-pi']['args'][-1]=='mcp'
    if filename=='mcp.json':
        assert servers['subagent-pi']['command']=='./bin/subagent-pi'
agy_mcp=json.loads((root/'mcp_config.json').read_text(encoding='utf-8'))['mcpServers']
assert list(agy_mcp)==['pi']
pi_srv=agy_mcp['pi']
assert pi_srv['command']=='node'
assert pi_srv['args']==['${PLUGIN_ROOT}/scripts/mcp-launcher.mjs','--host','agy']
assert pi_srv['timeoutSeconds'] >= MAX_WAIT_SECONDS + 30
assert pi_srv.get('tools',{}).get('pi_wait_agent_background',{}).get('background') == 'always'
assert (root/'scripts/mcp-launcher.mjs').is_file()
assert len((root/'skills/subagent-pi/SKILL.md').read_text(encoding='utf-8').splitlines())<=35
codex_tools=tools_for_host('codex')
agy_tools=tools_for_host('agy')
assert len(codex_tools)==len(TOOLS)==9
assert len(agy_tools)==len(TOOLS)+len(AGY_EXTRA_TOOLS)==10
assert len({t['name'] for t in agy_tools})==len(agy_tools)
for t in agy_tools:
    assert t['inputSchema']['additionalProperties'] is False
    assert set(t['inputSchema']['required'])<=set(t['inputSchema']['properties'])
for f in ('getting-started','lifecycle','configuration','recovery','troubleshooting','cli','architecture','testing','sources','inheritance'):
    assert (root/'docs'/f'{f}.md').is_file(),f
assert (root/'extensions/codex-mcp-bridge.ts').is_file()
print(f'Package structure OK; {len(codex_tools)} Codex / {len(agy_tools)} AGY MCP tools; no hooks. Host/schema-registry validation remains separate.')
