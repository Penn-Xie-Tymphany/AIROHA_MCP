@echo off
REM Run the AIROHA MCP server in the foreground (stdio). For manual debugging.
cd /d "%~dp0"
python -m airoha_mcp.server
