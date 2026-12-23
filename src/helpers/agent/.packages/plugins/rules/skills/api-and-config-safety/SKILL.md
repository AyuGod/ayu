---
name: api-and-config-safety
description: Safely update tool schemas, JSON/TOML configs, and env-backed settings without breaking consumers.
---

# API & Config Safety

1. Search all callers/consumers via `self_inspect(action="deps")` or `search_files` before renaming a parameter or config key.
2. Parse and validate modified JSON/TOML/YAML configs immediately after editing.
3. Keep secrets out of source files and logs; read credentials from env or `.env`.
4. Maintain explicit, documented defaults at the config owner rather than hidden fallbacks inside execution loops.

