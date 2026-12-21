"""Background maintenance owned by an application's lifespan."""

import asyncio
from contextlib import asynccontextmanager, closing, suppress
from functools import partial

import httpx
from fastapi.concurrency import run_in_threadpool
from loguru import logger

from nexus import monitoring, presence, remote_temp
from nexus.application.config import AppConfig
from nexus.application.runtime import Runtime
from nexus.database_switch import database_access
from nexus.services.catalog import forget_file


async def repeat(runtime, operation, seconds):
    while True:
        try:
            with database_access(runtime.config.data):
                await run_in_threadpool(operation)
        except BlockingIOError:
            pass
        except Exception as error:
            logger.bind(error_type=type(error).__name__).error("Background maintenance failed")
        await asyncio.sleep(seconds)


def reap_presence(runtime):
    with closing(runtime.database()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        presence.reap(db)


def collect(runtime):
    monitoring.housekeeping(
        runtime.database, runtime.storage, partial(forget_file, runtime), runtime.audit
    )
    runtime.recovery.collect()
    remote_temp.collect(runtime)


@asynccontextmanager
async def lifespan(app):
    runtime = Runtime(app.state.config or AppConfig.from_environment())
    await run_in_threadpool(runtime.start)
    runtime.commands = httpx.Client(timeout=8, trust_env=False)
    app.state.runtime = runtime
    tasks = []
    if app.state.background_tasks:
        tasks = [
            asyncio.create_task(repeat(runtime, partial(collect, runtime), 3600)),
            asyncio.create_task(repeat(runtime, partial(reap_presence, runtime), 15)),
        ]
    try:
        yield
    finally:
        runtime.commands.close()
        for task in tasks:
            task.cancel()
        for task in tasks:
            with suppress(asyncio.CancelledError):
                await task
