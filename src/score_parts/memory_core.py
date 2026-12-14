"""Immutable events and revision-scoped projections; adapters supply fact keys."""
from dataclasses import dataclass
from collections import defaultdict


@dataclass(frozen=True)
class Event:
    revision: int
    scope: str
    key: str
    value: str
    dependencies: tuple
    supersedes: int | None
    revoked: bool


class Memory:
    def __init__(self):
        self._events = []
        self._heads = {}
        self._until = {}
        self._children = defaultdict(set)

    @property
    def revision(self):
        return len(self._events)

    def get(self, revision):
        if type(revision) is not int or not 1 <= revision <= self.revision:
            raise ValueError("Unknown event")
        return self._events[revision-1]

    def append(self, scope, key, value, dependencies=(), *, revoke=False):
        deps = tuple(dependencies)
        if any(self.get(d).scope != scope or not self.valid(d) for d in deps):
            raise ValueError("Invalid or out-of-scope dependency")
        prev = self._heads.get((scope,key))
        if revoke and (prev is None or not self.valid(prev)):
            raise ValueError("No active event")
        rev = self.revision+1
        invalid = [prev] if prev else []
        while invalid:
            node = invalid.pop()
            if node not in self._until:
                self._until[node] = rev
                invalid.extend(self._children.get(node,()))
        if any(d in self._until for d in deps):
            # A replacement cannot depend on its own invalidated predecessor.
            self._until = {k:v for k,v in self._until.items() if v!=rev}
            raise ValueError("Self-invalidating update")
        self._events.append(Event(rev,scope,key,value,deps,prev,revoke))
        for d in deps:
            self._children[d].add(rev)
        self._heads[scope,key]=rev
        return rev

    def invalidate(self,scope,key):
        return self.append(scope,key,"",revoke=True)

    def valid(self, revision, at=None):
        event=self.get(revision)
        at=self.revision if at is None else at
        if not 0<=at<=self.revision:
            raise ValueError("Invalid revision")
        return not event.revoked and revision<=at<self._until.get(revision,self.revision+1)

    def resolve_state(self,scope,at=None):
        return {e.key:e for e in self._events if e.scope==scope and self.valid(e.revision,at)}

    def trace(self,revision):
        stack=[revision]
        seen=set()
        while stack:
            item=stack.pop()
            if item in seen:
                continue
            seen.add(item)
            event=self.get(item)
            yield event
            stack.extend(event.dependencies)
            if event.supersedes:
                stack.append(event.supersedes)

