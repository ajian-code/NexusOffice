"""ASGI process entry point; data initialization belongs to application lifespan."""

import sys

from loguru import logger

from nexus.application.factory import create_app

logger.remove()
logger.add(sys.stderr, serialize=True, diagnose=False, backtrace=False)
app = create_app()
