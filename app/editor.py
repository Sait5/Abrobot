from copy import deepcopy


class InvalidEdit(ValueError):
    pass


def find(offers, offer_id):
    return next((offer for offer in offers if offer["id"] == offer_id), None)


def rebalance(offers):
    active = [offer for offer in offers if offer["active"]]
    pinned = sum(offer["share"] for offer in active if offer["pinned"])
    unpinned = [offer for offer in active if not offer["pinned"]]
    remaining = 100 - pinned
    if remaining < len(unpinned) or (active and not unpinned and remaining):
        raise InvalidEdit("Закреплённые доли не позволяют распределить 100%.")

    if unpinned:
        share, remainder = divmod(remaining, len(unpinned))
        for index, offer in enumerate(unpinned):
            offer["share"] = share + int(index < remainder)
    return offers


def edit(current, action, offer_id, share=None):
    offers = deepcopy(current)
    offer = find(offers, offer_id)
    if action == "add":
        if offer is not None:
            raise InvalidEdit("Оффер уже есть в потоке. Архивный оффер можно вернуть.")
        offers.append({"id": offer_id, "active": True, "share": 0, "pinned": False})
    elif offer is None:
        raise InvalidEdit("Оффер не найден в потоке.")
    elif action == "restore":
        if offer["active"]:
            raise InvalidEdit("Оффер уже активен.")
        offer.update(active=True, share=0, pinned=False)
    elif not offer["active"]:
        raise InvalidEdit("Сначала верните оффер в поток.")
    elif action == "remove":
        offer.update(active=False, share=0, pinned=False)
    elif action == "pin":
        offer.update(pinned=True, share=offer["share"] if share is None else share)
    elif action == "unpin":
        offer["pinned"] = False
    return rebalance(offers)


def remote_payload(offers):
    return [
        {"offer_id": offer["id"], "share": offer["share"], "state": "active"}
        for offer in offers
        if offer["active"]
    ]


def merge_remote(published, remote):
    result = []
    for item in remote:
        before = find(published, item["offer_id"])
        active = item.get("state", "active") == "active"
        result.append({
            "id": item["offer_id"], "active": active,
            "share": item["share"] if active else 0,
            "pinned": bool(active and before and before["pinned"] and before["share"] == item["share"]),
        })
    seen = {offer["id"] for offer in result}
    result.extend(dict(offer, active=False, share=0, pinned=False) for offer in published if offer["id"] not in seen)
    return result
