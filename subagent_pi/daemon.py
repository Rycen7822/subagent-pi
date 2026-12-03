from __future__ import annotations
import asyncio
import json
import os
from pathlib import Path
import signal
import sys
from .common import MAX_FRAME, DELIVERY_OPS, AgentError, dumps, private_dir, read_frame, close_writer
from .runtime import Runtime
from .ipc import check_peer
from .schema import validate_op
from . import PROTOCOL_VERSION, ipc, locks
from .common import IS_WINDOWS

async def serve(home: Path):
    if not (sys.platform.startswith('linux') or IS_WINDOWS): raise AgentError('unsupported_platform','Linux/WSL2 or Windows is required')
    private_dir(home)
    fd=os.open(home/'daemon.lock',os.O_RDWR|os.O_CREAT,0o600)
    if not locks.try_lock(fd):
        os.close(fd); return
    runtime=None
    clients=set(); operations=set()
    try:
        runtime=Runtime(home)
        ipc.remove(home)
        server=None
        def begin_shutdown():
            if runtime.shutdown_requested.is_set():
                return
            ipc.remove(home)
            if server is not None:
                server.close()
            runtime.shutdown_requested.set()
        runtime.on_shutdown_requested=begin_shutdown
        runtime.has_active_clients=lambda: bool(clients or operations)
        async def handle(reader,writer):
            current=asyncio.current_task(); clients.add(current)
            job=None; disconnected=None; reservation=None; delivered=None; op=None
            try:
                try:
                    check_peer(writer)
                    req=await asyncio.wait_for(read_frame(reader),10)
                    if runtime.shutdown_requested.is_set():
                        raise AgentError('daemon_stopping','Daemon is shutting down; reconnect to start a fresh daemon')
                    if not isinstance(req,dict): raise AgentError('invalid_request','Expected an object')
                    if req.get('v')!=PROTOCOL_VERSION: raise AgentError('version_mismatch','Client/daemon protocol versions differ; drain and restart the daemon')
                    op=req.get('op'); params=req.get('params',{})
                    validate_op(op,params)
                    source=req.get('source')
                    if source is not None:
                        # Trusted-adapter channel: never model arguments or logs.
                        if not isinstance(source,dict) or not isinstance(source.get('env'),dict):
                            raise AgentError('invalid_request','source must be an object with an env object')
                        if source.get('host') is not None and source.get('host') not in ('auto','codex','agy'):
                            raise AgentError('invalid_request','source.host must be auto, codex or agy')
                        skey=source.get('spawn_scope_key')
                        if skey is not None and (not isinstance(skey,str) or len(skey)>64 or not skey.isalnum()):
                            raise AgentError('invalid_request','source.spawn_scope_key must be bounded alphanumeric text')
                        env=source['env']
                        if len(env)>64 or any(not isinstance(k,str) or len(k)>128 or not isinstance(v,str) or len(v)>16384 for k,v in env.items()):
                            raise AgentError('invalid_request','source env snapshot exceeds bounds')
                    track_delivery=op in DELIVERY_OPS and req.get('delivery_receipt') is True
                    if track_delivery: reservation=runtime.parent_notifications.reserve_delivery(op,params,source)
                    job=asyncio.create_task(runtime.dispatch(op,params,source)); operations.add(job)
                    job.add_done_callback(operations.discard)
                    if op=='wait':
                        disconnected=asyncio.create_task(reader.read(1))
                        done,_=await asyncio.wait({job,disconnected},return_when=asyncio.FIRST_COMPLETED)
                        if disconnected in done and not job.done():
                            job.cancel(); await asyncio.gather(job,return_exceptions=True); return
                        disconnected.cancel()
                        await asyncio.gather(disconnected,return_exceptions=True)
                    value=await asyncio.shield(job)
                    if track_delivery: await runtime.parent_notifications.settle_delivery(reservation,op,value)
                    runtime.maybe_auto_stop(bool((clients-{current}) or (operations-({job} if job else set()))))
                    reply={'ok':True,'result':value}
                except AgentError as e: reply={'ok':False,'error':e.as_dict()}
                except (json.JSONDecodeError,UnicodeDecodeError): reply={'ok':False,'error':{'code':'invalid_json','message':'Invalid JSON request'}}
                except asyncio.CancelledError: raise
                except Exception as e:
                    print(f'IPC operation failed: {type(e).__name__}: {e}',file=sys.stderr)
                    reply={'ok':False,'error':{'code':'internal_error','message':'Runtime failure. Inspect the ledger before retrying.'}}
                async with asyncio.timeout(10):
                    writer.write((dumps(reply)+'\n').encode()); await writer.drain()
                    if reply['ok'] and track_delivery:
                        receipt=await read_frame(reader)
                        if receipt=={'received':True}: delivered=value
            except (OSError,asyncio.TimeoutError,ValueError):
                pass  # No delivery receipt: pending attention becomes eligible again.
            finally:
                if disconnected: disconnected.cancel()
                runtime.parent_notifications.release_delivery(reservation,op,delivered)
                clients.discard(current)
                await close_writer(writer)
                runtime.maybe_auto_stop()
        server=await ipc.serve(handle,home)
        loop=asyncio.get_running_loop()
        if not IS_WINDOWS:
            for sig in (signal.SIGINT,signal.SIGTERM): loop.add_signal_handler(sig,begin_shutdown)
        runtime.notify()  # Deliver durable pending attention, including restart reconciliation.
        watchdog=asyncio.create_task(runtime.idle_loop())
        async with server:
            await runtime.shutdown_requested.wait()
        # New mutations stop at socket close. Give admitted operations and replies a bounded drain window.
        for tasks,limit in ((operations,35),(clients,10)):
            if tasks:
                _,pending=await asyncio.wait(tasks,timeout=limit)
                for t in pending: t.cancel()
                await asyncio.gather(*pending,return_exceptions=True)
        watchdog.cancel(); await asyncio.gather(watchdog,return_exceptions=True)
        await runtime.shutdown()
    finally:
        ipc.remove(home)
        locks.unlock(fd); os.close(fd)
