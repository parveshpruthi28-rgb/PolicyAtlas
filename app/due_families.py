"""Group only the already-filtered due policies, without expanding to other relatives."""

from app.families import premium_summary


def due_families(policies: list[dict]) -> list[dict]:
    groups = {}
    for policy in policies:
        values = policy["values"]
        code = policy["fc_code"]
        key = "family:" + code if code.strip() else "policy:" + values["policy_number"]
        group = groups.setdefault(key, {
            "id": key, "fc_code": code if code.strip() else None,
            "name": values["policy_holder"], "policies": [],
        })
        group["policies"].append(policy)
    for group in groups.values():
        records = group["policies"]
        group["family_head"] = records[0].get("family_head")
        if group["family_head"]:
            group["name"] = group["family_head"]["name"]
            records.sort(key=lambda p: p.get("family_role") != "head")
        group["policy_count"] = len(records)
        group["phones"] = list(dict.fromkeys(p["values"]["mobile"] for p in records if p["values"]["mobile"].strip()))
        group["addresses"] = list(dict.fromkeys(p["values"]["address"] for p in records if p["values"]["address"].strip()))
        group.update(premium_summary(records))
    # Sort complete groups before API pagination; the PDF uses this same order.
    return sorted(groups.values(), key=lambda group: (
        not group["name"].strip(), group["name"].strip().casefold(),
        group["fc_code"] or "", group["id"],
    ))
