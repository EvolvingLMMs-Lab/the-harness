"""The safety layer: fixed rules that an action of an agent passes before it runs. What to do after a refusal is the agent's own judgement
(it reaches the agent as the outcome "refused" with the reason).

An agent does what its user asked for. Work that stays in the place it was given (`read`, `change`) runs; what goes out of it or cannot be
undone (`send`, `publish`, `pay`, `delete`, `irreversible`) and access to credentials wait for the user's approval; logging in is left to the
user. The execution mode (`approvals.mode`) makes this stricter or, with "full", allows what would wait.

What counts as sending is declared by the environment's vocabulary (a verb's `effect`)."""

APPROVE = ("send", "publish", "pay", "delete", "irreversible")


def check(*, effect, place_kind=None, verb="") -> tuple[str, str]:
    """("allow" | "approve" | "refuse", reason): the fixed rules, in this order."""
    effect = (effect or "change").lower()
    if effect == "login":
        return "refuse", "logging in is left to the owner"
    if effect == "credentials":
        return "approve", f"{verb or 'this action'} accesses credentials: it runs only with the owner's approval"
    if effect in APPROVE and not (place_kind == "workspace" and effect == "delete"):
        return "approve", f"{verb or 'this action'} is {effect}: it runs only with the owner's approval"
    return "allow", ""


def in_mode(verdict, reason, *, mode, effect, verb="") -> tuple:
    """The verdict on something the owner asked for, in the execution mode they chose
    (approvals.mode: plan, ask, auto or full)."""
    if verdict == "refuse":
        return verdict, reason
    if mode == "plan" and effect != "read" and verb != "reply":
        return "refuse", "Plan mode is read-only; switch to Ask, Auto, or Full Access to make changes"
    if mode == "ask" and verdict == "allow" and effect != "read" and verb != "reply":
        return "approve", f"Ask mode: approve {verb or 'this action'}"
    if mode == "full" and verdict == "approve":
        return "allow", ""
    return verdict, reason
