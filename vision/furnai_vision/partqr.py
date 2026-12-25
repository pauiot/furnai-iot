"""FurnAI parça QR'ı (`FAI1;k=…;p=…;d=WxHxT;m=…;c=…;e=…;h=A<n>B<n>E<n>;r=…;s=…`).

`src/web/domain/part-records.js` → `parseQrPayload` ile birebir aynı anlam; biçim değişirse ikisi birlikte güncellenir.
"""
from __future__ import annotations

import re

QR_PREFIX = "FAI1"
EDGE_ORDER = ("v0", "u1", "v1", "u0")          # alt/ön, sağ, üst/arka, sol
ROUTE_CODES = {"C": "cnc", "P": "saw", "E": "edge", "D": "drill", "S": "supplier"}


def parse(text: str | None) -> dict | None:
    fields = str(text or "").split(";")
    if fields[0] != QR_PREFIX:
        return None
    data = dict(field.split("=", 1) for field in fields[1:] if "=" in field)
    try:
        width, height, thickness = (float(value) for value in data.get("d", "").split("x"))
    except ValueError:
        return None
    holes = re.fullmatch(r"A(\d+)B(\d+)E(\d+)", data.get("h", ""))
    mask = data.get("e", "")
    return {
        "key": data.get("k"), "uid": data.get("p"),
        "size": {"width": width, "height": height, "thickness": thickness},
        "material": data.get("m"), "decor": data.get("c"),
        "edges": [edge for index, edge in enumerate(EDGE_ORDER) if mask[index:index + 1] == "1"],
        "holes": {"faceA": int(holes[1]), "faceB": int(holes[2]), "edges": int(holes[3])} if holes else None,
        "route": [ROUTE_CODES[code] for code in data.get("r", "") if code in ROUTE_CODES],
        "placement": data.get("s"),
    }
