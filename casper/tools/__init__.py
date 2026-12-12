"""The tool subsystem: what a tool is, what exists, and what runs.

Three modules, three jobs: `definition.py` describes a tool, `registry.py`
holds the tools CASPER knows, and `executor.py` runs one. The permission gate
is a separate subsystem — the executor runs what it is handed, and the gate
decides what it is handed (ARCHITECTURE.md §3.17).
"""

from .definition import ToolDefinition
from .executor import MAX_OUTPUT_CHARS, ToolExecutor, ToolHandler
from .files import FileAccessError, read_file, read_file_tool
from .registry import ToolRegistry
from .search import SearchError, web_search, web_search_tool

__all__ = [
    "MAX_OUTPUT_CHARS",
    "FileAccessError",
    "SearchError",
    "ToolDefinition",
    "ToolExecutor",
    "ToolHandler",
    "ToolRegistry",
    "read_file",
    "read_file_tool",
    "web_search",
    "web_search_tool",
]
