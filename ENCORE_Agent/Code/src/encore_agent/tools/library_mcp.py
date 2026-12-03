"""Optional, read-only MCP access to configured research libraries."""

import asyncio
import json
import os


READ_ONLY_TOOLS = {
    "zotero": frozenset({
        "zotero_search_items", "zotero_get_item_metadata", "zotero_get_item_children",
        "zotero_get_item_fulltext", "zotero_read_pdf_pages", "zotero_get_annotations",
    }),
    "mendeley": frozenset({
        "mendeley_search_library", "mendeley_get_document", "mendeley_search_catalog",
        "mendeley_get_by_doi", "mendeley_get_document_text", "mendeley_get_annotations",
    }),
}


def _compact_schema(value):
    if isinstance(value, dict):
        return {key: ({name: _compact_schema(schema) for name, schema in item.items()}
                      if key in ("properties", "$defs", "patternProperties") and isinstance(item, dict)
                      else _compact_schema(item))
                for key, item in value.items() if key not in ("description", "title", "examples", "$comment")}
    if isinstance(value, list):
        return [_compact_schema(item) for item in value]
    return value


def _server_parameters(server: str):
    from mcp import StdioServerParameters
    from mcp.client.stdio import get_default_environment

    prefix = f"ENCORE_{server.upper()}_MCP_"
    command = os.environ.get(prefix + "COMMAND")
    if not command:
        return None
    args = json.loads(os.environ.get(prefix + "ARGS", "[]"))
    if not isinstance(args, list) or any(not isinstance(arg, str) for arg in args):
        raise ValueError("MCP arguments must be a JSON array of strings")
    env = get_default_environment()
    env.update({key: value for key, value in os.environ.items()
                if key.startswith(server.upper() + "_")})
    return StdioServerParameters(command=command, args=args, env=env)


async def _request(server: str, tool: str | None = None, arguments: dict | None = None):
    from mcp import Client

    params = _server_parameters(server)
    if params is None:
        return [] if tool is None else {"ok": False, "error": "server_not_configured"}
    async with Client(params, read_timeout_seconds=15) as client:
        if tool is None:
            response = await client.list_tools()
            return [{"name": item.name, "schema": _compact_schema(item.input_schema)}
                    for item in response.tools if item.name in READ_ONLY_TOOLS[server]]
        result = await client.call_tool(tool, arguments)
        if result.is_error:
            return {"ok": False, "error": "tool_error"}
        content = result.structured_content
        if content is None:
            content = "\n".join(item.text for item in result.content if item.type == "text")
        text = json.dumps(content, ensure_ascii=False) if not isinstance(content, str) else content
        return {"ok": True, "text": text[:4000], "truncated": len(text) > 4000}


def discover_tools(log=None) -> dict:
    """List permitted tools; an unavailable server does not stop the agent."""
    available = {}
    for server in READ_ONLY_TOOLS:
        if not os.environ.get(f"ENCORE_{server.upper()}_MCP_COMMAND"):
            continue
        try:
            tools = asyncio.run(asyncio.wait_for(_request(server), timeout=20))
            # Keep complete validation schemas, with a limit for each tool.
            selected = []
            for tool in tools:
                if len(json.dumps(tool)) <= 8000:
                    selected.append(tool)
            if selected:
                available[server] = selected
            if log:
                log.record("library_mcp_discovery", server=server, status="available" if selected else "no_read_tools")
        except Exception:
            if log:
                log.record("library_mcp_discovery", server=server, status="unavailable")
    return available


def call_tool(available: dict, server: str, name: str, arguments: dict) -> dict:
    """Validate against discovery and a fixed allowlist before invoking MCP."""
    if server not in READ_ONLY_TOOLS or name not in READ_ONLY_TOOLS[server]:
        raise ValueError("MCP tool is not permitted")
    tool = next((item for item in available.get(server, []) if item["name"] == name), None)
    if tool is None:
        raise ValueError("MCP tool is not available")
    if name == "zotero_read_pdf_pages" and arguments.get("format") == "image":
        raise ValueError("Only PDF text is permitted")
    if len(json.dumps(arguments)) > 4000:
        raise ValueError("MCP arguments exceed the limit")
    try:
        from jsonschema import Draft202012Validator
        Draft202012Validator(tool["schema"]).validate(arguments)
    except ImportError as exc:
        raise ValueError("MCP client is unavailable") from exc
    except Exception as exc:
        raise ValueError("MCP arguments do not match the tool schema") from exc
    try:
        return asyncio.run(asyncio.wait_for(_request(server, name, arguments), timeout=20))
    except Exception:
        return {"ok": False, "error": "server_unavailable"}
