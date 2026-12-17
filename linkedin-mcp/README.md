# linkedin-mcp

Additions to the `mcp-server-linkedin` MCP server. `bin/linkedin-mcp` loads them when it starts the server.

## attachments.py

Adds two tools to the server's messaging group:

| Tool | Result |
| --- | --- |
| `list_attachments(thread_id)` | The files sent in one conversation, as `[{name, size}]` |
| `download_attachment(thread_id, filename)` | One file, saved under `~/Downloads/LinkedIn attachments/<thread>/` |

The stock server reads a conversation as text. Thus a document that a recruiter sends shows as a name with no way to get the file. These tools open the thread in the server's own signed-in browser page and click the Download button of the file card. A request through the browser context is the fallback when the click gives no file.

The tools read only. They send no message and change nothing on LinkedIn. To open a thread can mark it as read.

A downloaded file is data from another person. Do not run it.

## Repair

LinkedIn gives the file card no stable identifier, so the module finds each card from its Download control. If a thread shows a file and `list_attachments` returns nothing, call it with `debug: true`. The result then includes the HTML of each candidate card. Adjust `_FIND_JS` to match.

The module uses two internals of the server (`extractor._conversations` and its page session). After an upgrade of `mcp-server-linkedin`, a moved internal makes the wrapper print `attachment tools not registered` on stderr. The stock tools continue to work.
