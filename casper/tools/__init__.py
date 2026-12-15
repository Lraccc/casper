"""The tool subsystem: what a tool is, what exists, and what runs.

Three modules, three jobs: `definition.py` describes a tool, `registry.py`
holds the tools CASPER knows, and `executor.py` runs one. The permission gate
is a separate subsystem — the executor runs what it is handed, and the gate
decides what it is handed (ARCHITECTURE.md §3.17).
"""

from .definition import ToolDefinition
from .executor import MAX_OUTPUT_CHARS, ToolExecutor, ToolHandler
from .files import (
    FileAccessError,
    list_files,
    list_files_tool,
    read_file,
    read_file_tool,
    write_file,
    write_file_tool,
)
from .process import ProcessListError, process_list, process_list_tool
from .registry import ToolRegistry
from .search import SearchError, web_search, web_search_tool
from .system import SystemInfoError, system_info, system_info_tool
from .web import WebFetchError, fetch, validate_fetch_url, web_fetch, web_fetch_tool

__all__ = [
    "MAX_OUTPUT_CHARS",
    "FileAccessError",
    "ProcessListError",
    "SearchError",
    "SystemInfoError",
    "ToolDefinition",
    "ToolExecutor",
    "ToolHandler",
    "ToolRegistry",
    "WebFetchError",
    "fetch",
    "list_files",
    "list_files_tool",
    "process_list",
    "process_list_tool",
    "read_file",
    "read_file_tool",
    "system_info",
    "system_info_tool",
    "validate_fetch_url",
    "web_fetch",
    "web_fetch_tool",
    "web_search",
    "web_search_tool",
    "write_file",
    "write_file_tool",
]
