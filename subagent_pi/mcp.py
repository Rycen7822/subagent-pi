"""Dependency-free MCP JSON-RPC stdio subset: initialize, tools, ping, cancellation."""
from __future__ import annotations
import asyncio
import hashlib
import json
import os
from pathlib import Path
import sys
from . import __version__
from .client import call_timeout, request
from .common import DELIVERY_OPS, AgentError, dumps
from .schema import TOOLS, BY_NAME, tools_for_host, validate, validate_op
from .parent import capture
from .stdio import Stdio, OutputClosed

VERSIONS=('2025-06-18','2025-03-26','2024-11-05')
HOSTS=('auto','codex','agy')

def success_result(value):
    return {'content':[{'type':'text','text':dumps(value)}],
            'structuredContent':value, 'isError':False}


def scope_source(home, parent, host='auto', explicit_host=None, codex_home=None, agy_home=None, spawn_scope_key=None):
    from .inheritance import scope_source_snapshot
    effective_host='codex' if parent else (host if host in ('codex','agy') else None)
    source = scope_source_snapshot(
        home, {k:v for k,v in os.environ.items() if k != 'CODEX_THREAD_ID'},
        host=effective_host, explicit_host=explicit_host, codex_home=codex_home, agy_home=agy_home,
    )
    if effective_host: source['host']=effective_host
    if spawn_scope_key: source['spawn_scope_key']=spawn_scope_key
    return {**source, 'parent':parent}

async def serve_mcp(home, host='auto'):
    host=(host or os.environ.get('PI_AGENTS_HOST') or 'auto').strip().lower()
    if host not in HOSTS: raise AgentError('invalid_argument',f'Unknown MCP host: {host}')
    is_agy=host=='agy'
    stdio=await Stdio().open()
    reader=stdio.reader
    tasks={}; initialized=False
    bound_scopes={}; active_scopes={}
    output=stdio.output
    async def error(rid,code,message):
        await output({'jsonrpc':'2.0','id':rid,'error':{'code':code,'message':message}})
    async def dispatch(msg):
        try: await respond(msg)
        except (OutputClosed,asyncio.CancelledError):
            pass  # Disconnect/cancel never cancels a daemon-owned mutation.
    async def respond(msg):
        nonlocal initialized
        rid=msg.get('id'); method=msg.get('method'); p=msg.get('params') or {}
        try:
            if not isinstance(p,dict): await error(rid,-32602,'params must be an object'); return
            if method=='initialize':
                offered=p.get('protocolVersion')
                version=offered if offered in VERSIONS else VERSIONS[0]
                initialized=True
                instructions=(
                    'Start pi_spawn_agent with the actual workspace cwd to open a scope, then pass the returned scope explicitly on every subsequent call because Antigravity shares one MCP server across conversations. Use pi_wait_agent for foreground blocking waits or quick checks (timeout_seconds=0), and pi_wait_agent_background for long or parallel waits that wake you asynchronously. Management scope/close/recovery operations use the subagent-pi CLI. Tasks run outside Antigravity native subagents and swarms. Keep mutation request_id stable for retries.'
                    if is_agy else
                    'Start pi_spawn_agent with the actual workspace cwd to bind this connection. Management scope/recovery operations remain available through the CLI or explicit legacy calls. Tasks run outside the host native subagent runtime. Bound Codex parents receive queued attention on completion, failure, stop or questions. Use inspect detail=full for notification diagnostics; unbound callers must use wait. Keep mutation request_id stable for retries.'
                )
                result={'protocolVersion':version,'capabilities':{'tools':{'listChanged':False}},
                        'serverInfo':{'name':'subagent-pi','version':__version__},
                        'instructions':instructions}
            elif method=='ping': result={}
            elif not initialized: await error(rid,-32002,'Initialize first'); return
            elif method=='tools/list': result={'tools':[{k:v for k,v in t.items() if k!='_op'} for t in tools_for_host(host)]}
            elif method=='tools/call':
                spec=BY_NAME.get(p.get('name'))
                if not spec: await error(rid,-32602,'Unknown tool'); return
                meta=p.get('_meta') or {}
                caller=meta.get('threadId') if isinstance(meta,dict) else None
                parent=capture(dict(os.environ),caller)
                caller=parent['thread_id'] if parent else None
                shared_anonymous=is_agy and caller is None
                args=p.get('arguments',{})
                validate(args,spec['inputSchema'])
                args=dict(args)
                pinned_scope=os.environ.get('PI_AGENTS_SCOPE')
                cached_scope=lambda cwd: pinned_scope or (None if shared_anonymous else bound_scopes.get((caller,cwd)))
                if spec['_op']=='scope_open' and not args.get('scope'):
                    existing=cached_scope(args.get('cwd'))
                    if existing: args['scope']=existing
                    if is_agy and 'label' not in args: args['label']='AGY Pi delegation'
                elif spec['_op']!='scope_open' and not args.get('scope'):
                    if not shared_anonymous and caller in active_scopes:
                        args['scope']=active_scopes[caller]
                    elif shared_anonymous and pinned_scope and spec['_op']!='spawn':
                        args['scope']=pinned_scope
                if spec['_op']=='spawn' and not args.get('scope') and args.get('cwd'):
                    # Single-step spawn: in shared anonymous AGY mode derive a durable scope
                    # from (cwd, request_id) so lost-reply retries hit request_begin idempotency
                    # while distinct chats stay isolated; Codex keeps pinned/connection binding.
                    existing=cached_scope(args['cwd'])
                    spawn_key=None
                    if shared_anonymous and not existing:
                        norm_cwd=str(Path(args['cwd']).expanduser().resolve())
                        spawn_key=hashlib.sha256(dumps(['agy_first_spawn',norm_cwd,args['request_id']]).encode()).hexdigest()[:20]
                    lazy={'cwd':args['cwd'],**({'scope':existing} if existing else {}),**({'label':'AGY Pi delegation'} if is_agy else {})}
                    source=scope_source(home,parent,host=host,spawn_scope_key=spawn_key)
                    opened=await request(home,'scope_open',lazy,timeout=call_timeout('scope_open',lazy,home),source=source)
                    if not shared_anonymous:
                        active_scopes[caller]=opened['scope']; bound_scopes[(caller,args['cwd'])]=opened['scope']
                    args['scope']=opened['scope']
                validate_op(spec['_op'],args)
                timeout=call_timeout(spec['_op'],args,home)
                source={'env':{},'parent':parent} if parent else None
                if spec['_op']=='scope_open':
                    source=scope_source(home,parent,host=host,explicit_host=args.get('host_source'),
                                        codex_home=args.get('codex_home'),agy_home=args.get('agy_home'))
                async def write_result(value):
                    await output({'jsonrpc':'2.0','id':rid,'result':success_result(value)})
                if spec['_op'] in DELIVERY_OPS:
                    await request(home,spec['_op'],args,timeout=timeout,source=source,on_result=write_result)
                    return
                value=await request(home,spec['_op'],args,timeout=timeout,source=source)
                if spec['_op']=='scope_open' and not shared_anonymous:
                    active_scopes[caller]=value['scope']; bound_scopes[(caller,args['cwd'])]=value['scope']
                result=success_result(value)
            else: await error(rid,-32601,'Method not found'); return
            await output({'jsonrpc':'2.0','id':rid,'result':result})
        except AgentError as e:
            if method=='tools/call':
                await output({'jsonrpc':'2.0','id':rid,'result':{'content':[{'type':'text','text':dumps({'error':e.as_dict()})}],'isError':True}})
            else: await error(rid,-32602,e.message)
        except OutputClosed: raise
        except Exception as e:
            print(f'MCP: {type(e).__name__}: {e}',file=sys.stderr)
            await error(rid,-32603,'Internal error; check the local daemon log')
    try:
        while not stdio.closed:
            try: line=await reader.readline()
            except ValueError: await error(None,-32700,'Frame too large'); break
            if not line: break
            try: msg=json.loads(line)
            except (ValueError,UnicodeError): await error(None,-32700,'Parse error'); continue
            if not isinstance(msg,dict) or msg.get('jsonrpc')!='2.0' or not isinstance(msg.get('method'),str):
                await error(None,-32600,'Invalid request'); continue
            method=msg['method']
            if method=='notifications/cancelled':
                params=msg.get('params') or {}; target=params.get('requestId') if isinstance(params,dict) else None
                if isinstance(target,(str,int)) and target in tasks: tasks[target].cancel()
                continue
            if 'id' not in msg: continue
            rid=msg['id']
            if isinstance(rid,bool) or not isinstance(rid,(int,str)):
                await error(None,-32600,'Request id must be a string or integer'); continue
            if rid in tasks: await error(rid,-32600,'Duplicate in-flight request id'); continue
            t=asyncio.create_task(dispatch(msg)); tasks[rid]=t
            t.add_done_callback(lambda _,key=rid:tasks.pop(key,None))
    except OutputClosed:
        pass
    finally:
        stdio.close()
        for task in list(tasks.values()): task.cancel()
        await asyncio.gather(*list(tasks.values()),return_exceptions=True)
