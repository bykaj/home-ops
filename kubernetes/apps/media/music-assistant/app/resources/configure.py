"""Set the network settings Music Assistant only reads from its settings file.

Left on "auto", it gives speakers the address of the pod's default route. That is
the Cilium address, which the speakers can't reach.
"""

import json
import os
from pathlib import Path

path = Path("/data/settings.json")
settings = json.loads(path.read_text()) if path.exists() else {}

for domain, key, value in (
    ("streams", "publish_ip", os.environ["PUBLISH_IP"]),
    ("webserver", "base_url", os.environ["BASE_URL"]),
):
    config = settings.setdefault("core", {}).setdefault(domain, {})
    config["domain"] = domain
    config.setdefault("values", {})[key] = value
    print(f"{domain}.{key} = {value}")

tmp = path.with_suffix(".tmp")
tmp.write_text(json.dumps(settings, indent=2))
tmp.replace(path)
