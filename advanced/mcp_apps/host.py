"""A local MCP Apps host for the case-review demo."""

from pathlib import Path

from mcp import Client
from mcp.client.extension import advertise
from mcp.server.apps import APP_MIME_TYPE, EXTENSION_ID
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse
from starlette.routing import Route

from .server import HERE, URI, build_server

server = build_server(Path.cwd())
apps_extension = advertise(EXTENSION_ID, {"mimeTypes": [APP_MIME_TYPE]})


async def index(request: Request) -> FileResponse:
    return FileResponse(HERE / "host.html", media_type="text/html")


async def resource(request: Request) -> JSONResponse:
    async with Client(server, extensions=[apps_extension]) as client:
        resource_result = await client.read_resource(URI)
    content = resource_result.contents[0]
    return JSONResponse({"html": content.text, "mimeType": content.mime_type})


async def list_cases(request: Request) -> JSONResponse:
    async with Client(server, extensions=[apps_extension]) as client:
        result = await client.call_tool("list_cases")
    return JSONResponse(result.structured_content)


async def call_tool(request: Request) -> JSONResponse:
    # The local host forwards only its review and flag bridge operations.
    origin = request.headers.get("origin")
    if origin and origin != str(request.base_url).rstrip("/"):
        return JSONResponse({"error": "Origin refused"}, status_code=403)
    tool = request.path_params["tool"]
    if tool not in {"review_case", "flag_case"}:
        return JSONResponse({"error": "Unsupported bridge operation"}, status_code=404)
    payload = await request.json()
    if not isinstance(payload, dict):
        return JSONResponse({"error": "Expected arguments object"}, status_code=400)
    async with Client(server, extensions=[apps_extension]) as client:
        result = await client.call_tool(tool, payload)
    return JSONResponse(result.model_dump(by_alias=True, exclude_none=True, mode="json"))


app = Starlette(routes=[
    Route("/", index), Route("/resource", resource), Route("/cases", list_cases),
    Route("/tools/{tool}", call_tool, methods=["POST"]),
])

