# Private applications (ADR-0052)

One reviewed file per application on this computer: `<id>.toml`. Empty by default: nothing can be
called until the owner adds a file here and starts the gateway with `PEL_ENABLE_PRIVATE_APIS=true`.

```toml
id = "crm"                          # the file name without .toml
version = 1
display_name = "Customer list"
description = "Our own customer list, run on this computer."
base_url = "http://127.0.0.1:18990" # only 127.0.0.1, and never a port of MCP-PEL or a model server
roles = ["financial_analyst"]       # who may use it; the policy private_apis_v1 must allow them too
label = "L2"                        # of its answers; L0, L1 or L2

[credential]                        # leave out when the application needs none
file = "private_api_crm"            # the key's file in ~/.config/mcp-pel/secrets, mode 600
header = "Authorization"
scheme = "Bearer"

[[actions]]
id = "get_customer"
description = "One customer by number."
method = "GET"
path = "/v1/customers/{number}"
effect = "read"                     # only a GET; everything else is "write" and needs an approval
input_schema = '''{"type":"object","properties":{"number":{"type":"integer","minimum":1}},"required":["number"]}'''
output_schema = '''{"type":"object","properties":{"number":{"type":"integer"},"city":{"type":["string","null"]}},"required":["number"]}'''
```

- Parameters named in `path` go there; the others go in the query (GET, DELETE) or the JSON body.
- An answer that is a list is read as `{"items": [...]}`.
- Only the fields named in `output_schema` leave the application's answer; the rest is left out.
- `tools/import_openapi.py` can draft the actions from the application's OpenAPI file.
- The working example the tests use is `tests/fixtures/private_apis/synthetic-shop.toml`.
