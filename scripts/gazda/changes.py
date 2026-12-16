"""Confirmed changes can coexist if they touch different fields."""
import sync_site_facts

from . import publishing


def values(facts):
    return dict(zip(publishing.FIELDS, sync_site_facts.values(facts), strict=True))


def delta(old, new):
    before = values(old)
    return {name: [before[name], value] for name, value in values(new).items() if value != before[name]}


def scheduled(current, item):
    pending = item["pending"]
    if pending["original"] == publishing.digest(current):
        return pending
    fields = values(current)
    change = item["delta"]
    if any(fields[key] != old for key, (old, _) in change.items()):
        raise publishing.Conflict("The same field changed after scheduling")
    requested = {key: str(new) for key, (_, new) in change.items()}
    revised, _ = publishing.prepare(current, requested, ", ".join(requested.values()))
    if delta(current, revised["facts"]) != change:
        raise publishing.Conflict("A scheduled value no longer matches")
    revised["nonce"] = pending["nonce"]
    return revised
