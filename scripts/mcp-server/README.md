# CEQ MCP

`list_public_workflow_templates` reads the anonymous CEQ workflow library. It
returns up to 20 template IDs, names and categories. Brand Books and tenant
assets stay behind the existing CEQ authorization. The local tool needs no
account or credential and submits no workflows.

Configure your MCP client to launch `uv` with these arguments. Replace the two
example paths with absolute paths to this checkout:

```json
{
  "command": "uv",
  "args": [
    "run", "--locked", "--no-dev", "--project",
    "/path/to/ceq/scripts/mcp-server",
    "python", "/path/to/ceq/scripts/mcp-server/server.py"
  ]
}
```

Run `uv run --locked pytest` from this directory to check the protocol schema,
response projection and request limits with fixtures.
