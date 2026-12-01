"""Recognize the issued data-hall device takeoff package."""


TAKEOFF_HEADERS = ["type_mark", "description", "quantity"]
LOCATION_HEADERS = ["sheet", "type_mark", "grid_bay", "condition", "count"]
BOM_HEADERS = ["line_item", "description", "for_type_mark", "condition", "quantity",
               "unit", "unit_price", "extended_price"]
REGISTER_HEADERS = ["family", "document", "clause", "value", "how_satisfied"]


def device_takeoff_package_contract(instruction: str, deliverables: list[str]) -> dict | None:
    normalized = " ".join(instruction.replace("`", "").replace("**", "").split())
    names = ("takeoff.csv", "locations.csv", "bom.csv", "register.csv", "basis.md")
    if ("Device takeoff and priced bill of materials for a data hall -- ec_0205_d100" not in normalized
            or "takeoff criteria manual" not in normalized
            or any(name not in normalized for name in names)
            or any(", ".join(headers) not in normalized
                   for headers in (TAKEOFF_HEADERS, LOCATION_HEADERS, BOM_HEADERS))):
        return None
    paths = [name for name in deliverables if name.endswith("/output/submission.zip")
             or name == "output/submission.zip"]
    if len(paths) != 1:
        return None
    return {
        "archive_path": paths[0],
        "evidence": "data-hall takeoff instruction and takeoff criteria manual section 3",
        "files": [
            {"name": names[0], "format": "csv", "headers": TAKEOFF_HEADERS},
            {"name": names[1], "format": "csv", "headers": LOCATION_HEADERS},
            {"name": names[2], "format": "csv", "headers": BOM_HEADERS},
            {"name": names[3], "format": "csv", "headers": REGISTER_HEADERS},
            {"name": names[4], "format": "markdown"},
        ],
    }
