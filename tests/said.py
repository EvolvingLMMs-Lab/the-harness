"""How the tests write a content of words, as it is kept, and get the words of one."""


def said(text, **more):
    return {"blocks": [{"type": "text", "text": text}]} | more


def words(content):
    return "\n".join(block["text"] for block in content["blocks"] if block["type"] == "text")
