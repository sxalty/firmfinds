"""Numbering sources as the workflow finds them."""

import threading

from firmfinds.core.models import ResearchGroup, Source

# ----- Source numbering -----


class SourceRegistry:
    """Gives every source a unique [id], including pages the agents find mid-run.

    The analysts run in parallel, so numbering goes through a lock.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._by_url: dict[str, Source] = {}
        self._next_id = 1

    def seed(self, sources: list[Source]) -> None:
        with self._lock:
            for source in sources:
                self._by_url[source.url] = source
                self._next_id = max(self._next_id, source.id + 1)

    def add(
        self,
        url: str,
        title: str,
        content: str,
        group: ResearchGroup,
        published_date: str | None = None,
    ) -> Source:
        """Register a page, or update it if already known; returns it with its id."""
        with self._lock:
            source = self._by_url.get(url)
            if source is None:
                source = Source(
                    id=self._next_id,
                    url=url,
                    title=title,
                    groups=[group],
                    published_date=published_date,
                    content=content,
                )
                self._by_url[url] = source
                self._next_id += 1
            else:
                if group not in source.groups:
                    source.groups.append(group)
                if len(content) > len(source.content):
                    source.content = content
            return source
