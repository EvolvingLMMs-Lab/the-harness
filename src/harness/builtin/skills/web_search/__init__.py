"""Web search from a program: delegates to the conversation host (runtime.search)."""

from harness.runtime.execution import control


class WebSearch:
    def search(self, query, results=5):
        """Search the web for `query`: a list of at most `results` (1 to 10) {"title", "url",
        "text"}."""
        query = " ".join(str(query).split())
        if not query:
            raise ValueError("search takes what to search for")
        return control.ask_host("web", action="search", query=query[:400], results=max(1, min(10, int(results))))
