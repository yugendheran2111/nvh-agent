"""Shared plumbing for the MCP servers in ``mcp_servers/`` (no engineering logic).

- :func:`create_server`: an ``MCPServer`` (mcp 2.x name of FastMCP) with
  logging to stderr only (stdout is the MCP channel on stdio).
- :func:`add_tool`: registers a function as a tool and wraps it so every call
  is written to the registry audit trail (tool, arguments, duration, status)
  and :class:`nvh_agent.pipeline.NvhToolError` becomes an MCP tool error whose
  text the agent can act on.
"""

import functools
import logging
import sys
import time
from collections.abc import Callable
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from nvh_agent.pipeline import NvhToolError, open_workspace

log = logging.getLogger("nvh_agent.mcp")


def configure_logging(level: int = logging.INFO) -> None:
    """Send all logging to stderr (never stdout, the MCP channel)."""
    root = logging.getLogger()
    for handler in list(root.handlers):
        root.removeHandler(handler)
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(logging.Formatter("%(asctime)s %(name)s %(levelname)s %(message)s"))
    root.addHandler(handler)
    root.setLevel(level)


def create_server(name: str, instructions: str) -> MCPServer:
    """Create a stdio MCP server with stderr logging."""
    configure_logging()
    return MCPServer(name, instructions=instructions, log_level="WARNING")


def audited(tool_name: str, fn: Callable[..., Any]) -> Callable[..., Any]:
    """Wrap a tool function with audit logging and error translation.

    Args:
        tool_name: Name recorded in the audit trail.
        fn: The tool implementation (keeps its signature and docstring).

    Returns:
        The wrapped function.

    """

    @functools.wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> Any:  # noqa: ANN401 - passes through
        t0 = time.perf_counter()
        status, error = "ok", None
        try:
            return fn(*args, **kwargs)
        except NvhToolError as exc:
            status, error = "error", str(exc)
            raise ToolError(error) from None
        except Exception as exc:
            status, error = "error", f"internal error: {type(exc).__name__}: {exc}"
            log.exception("tool %s failed", tool_name)
            raise ToolError(f"{error} (traceback in the server log on stderr)") from None
        finally:
            duration = time.perf_counter() - t0
            log.info("%s %s %.2f s", tool_name, status, duration)
            try:
                open_workspace().registry.log_call(tool_name, kwargs, duration, status, error)
            except Exception:  # audit must never break a tool call
                log.exception("audit logging failed for %s", tool_name)

    return wrapper


def add_tool(server: MCPServer, fn: Callable[..., Any]) -> Callable[..., Any]:
    """Register ``fn`` as an audited tool named after the function."""
    server.add_tool(audited(fn.__name__, fn), name=fn.__name__)
    return fn
