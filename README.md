# FlowIQ clients

The Python client, command line and MCP server for [FlowIQ](https://flowiq-labs.com), a search
engine over the services that answer on public IPv4 addresses: what each one returned to a
standard request, the product and version it stated, its certificate, its network.

| package | what it is | install |
|---|---|---|
| [`flowiq`](clients/python) | a Python client and the `flowiq` command | `pip install flowiq` |
| [`flowiq-mcp`](clients/mcp) | a read-only MCP server, so an assistant (Claude and others) can search FlowIQ | `pip install flowiq-mcp` |

Python 3.9 or later, standard library only, MIT licence.

## A key

Both need an API key, read from `FLOWIQ_API_KEY`. API access is part of FlowIQ's paid plans
(<https://flowiq-labs.com/pricing>). Your key is on <https://flowiq-labs.com/account>.

## In thirty seconds

```console
$ pip install flowiq
$ export FLOWIQ_API_KEY=...
$ flowiq count 'protocol:mongodb country:BR'
$ flowiq breakdown asn 'protocol:mongodb country:BR' --limit 10
$ flowiq domain example.com --limit 50
```

```python
from flowiq import FlowIQ

fq = FlowIQ()
fq.count("protocol:mongodb country:BR")["total_found"]
for s in fq.search("ip:203.0.113.0/24 last_seen:30d", limit=500, fields=["ip", "port", "protocol", "server"]):
    print(s["ip"], s["port"], s["protocol"], s["server"])
```

What every call costs, how failures are reported and how exports resume:
[clients/python/README.md](clients/python/README.md). The query language:
<https://flowiq-labs.com/help>. The API, in one file: [openapi.json](openapi.json), the same document
the server publishes at <https://flowiq-labs.com/api/openapi.json>.

## For an assistant

```json
{ "mcpServers": { "flowiq": { "command": "flowiq-mcp", "env": { "FLOWIQ_API_KEY": "..." } } } }
```

In Claude Code: `claude mcp add flowiq -- flowiq-mcp`. Eight read-only tools (search, count, host,
domain, breakdown, fields, query help, account); it cannot start an export, change your account or
contact a host. Details and the credit cost of each tool: [clients/mcp/README.md](clients/mcp/README.md).

## Examples

| file | what it does |
|---|---|
| [`examples/my_ranges.py`](examples/my_ranges.py) | what FlowIQ recorded on address ranges you are responsible for, as CSV |
| [`examples/how_many.py`](examples/how_many.py) | a count and its breakdowns, with the share of the most common response body (how a decoy set shows) |
| [`examples/names_under.py`](examples/names_under.py) | the names FlowIQ knows under your domain, as CSV |
| [`examples/claude_desktop_config.json`](examples/claude_desktop_config.json) | the MCP server in Claude Desktop |

## What FlowIQ records, and what it does not

FlowIQ sends benign, protocol-appropriate requests to public addresses and records what each
service returns. It never uses a user name or a password, never guesses one, never submits a form,
never tries an exploit, and identifies itself (<https://flowiq-labs.com/scanning-info>). A few probes
use what a protocol offers anyone without an account: the anonymous first message of an NTLM
negotiation to RDP servers, SNMP's default read community `public`, a SOCKS4/4a CONNECT check
towards 1.1.1.1 and example.com, memcached `stats`, a DNS `ANY` query, a RIP table request and a
Quake `getstatus`. It makes no claim that any host is vulnerable:
`last_seen` is the last time a service answered, and a version is what the service said.

If you operate a network and want it left out, the opt-out is on that same page; it is checked
before anything is sent, and approved addresses are removed from search and from host pages.

## Tests

```console
$ export FLOWIQ_OPENAPI=$PWD/openapi.json
$ (cd clients/python && python -m unittest)
$ (cd clients/mcp && python -m unittest)
$ python -m unittest discover -s examples
```

They run against a small fake server on a local port and use no network. `test_spec.py` holds that
fake server to `openapi.json`, so a client test that passes is a test of the shapes the real server
sends.

## Issues, security, licence

Bugs and questions: the issue tracker. A security problem in these clients: see
[SECURITY.md](SECURITY.md). MIT, see [LICENSE](LICENSE).
