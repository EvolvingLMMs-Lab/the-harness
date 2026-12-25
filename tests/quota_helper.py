"""The quota of an agent's model in tests."""
from types import SimpleNamespace

CHAT = SimpleNamespace(model="m", provider="test", base_url=None, prices={})


def use(model, dollars):
    """One execution that used `dollars`."""
    model.report(model.begin(CHAT), {"cost_usd": dollars}, finished=True)


def use_up(model, limit=1.0):
    """Set a limit and use it up: from now on the model does not execute."""
    model.change(limit=limit)
    use(model, limit)
    assert model.remaining().left == 0
