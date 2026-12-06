"""Canvas check: the nodes and edges must form one chain (architecture doc, "编排算法" step 1)."""

from __future__ import annotations

from dataclasses import dataclass

from shared.contracts import Edge, ErrorCode, Issue, Node, Track


@dataclass
class Chain:
    nodes: list[Node]  # in order along the chain
    edges: list[Edge]  # edges[i] goes from nodes[i] to nodes[i + 1]
    holds: frozenset[int] = frozenset()  # edges whose two nodes are the same pose: the arm stays (plan.py)

    def is_stop(self, i: int) -> bool:
        """First and last nodes always stop, and both ends of a staying edge."""
        return (i == 0 or i == len(self.nodes) - 1 or self.nodes[i].stop
                or i in self.holds or i - 1 in self.holds)


def order_chain(project: Track) -> tuple[Chain | None, list[Issue]]:
    """The nodes in chain order, or the problems that stop it from being one chain."""
    def bad(msg: str, node_id=None, edge_id=None) -> tuple[None, list[Issue]]:
        return None, [Issue(code=ErrorCode.BAD_CANVAS, message=msg, node_id=node_id, edge_id=edge_id)]

    nodes = {n.id: n for n in project.nodes}
    if len(nodes) != len(project.nodes):
        return bad("有重复的节点 id")
    if len({e.id for e in project.edges}) != len(project.edges):
        return bad("有重复的连线 id")
    if len(nodes) < 2 or not project.edges:
        return bad("至少要两个节点和一条连线")
    targets = {t.id for t in project.targets}
    out_edge: dict[str, Edge] = {}
    in_count: dict[str, int] = {n: 0 for n in nodes}
    for e in project.edges:
        for end in (e.from_, e.to):
            if end not in nodes:
                return bad(f"连线 {e.id} 连到不存在的节点 {end}", edge_id=e.id)
        if e.from_ == e.to:
            return bad(f"连线 {e.id} 首尾是同一个节点", edge_id=e.id)
        if e.from_ in out_edge:
            return bad(f"节点 {nodes[e.from_].name} 有不止一条出线", node_id=e.from_)
        out_edge[e.from_] = e
        in_count[e.to] += 1
        if in_count[e.to] > 1:
            return bad(f"节点 {nodes[e.to].name} 有不止一条入线", node_id=e.to)
        if e.type == "orbit" and e.target_id not in targets:
            return bad(f"连线 {e.id} 绕的目标点 {e.target_id} 不存在", edge_id=e.id)
    starts = [n for n, c in in_count.items() if c == 0]
    if len(starts) != 1:
        return bad("画布必须是一条单链：只能有一个起点")
    chain_nodes, chain_edges, cur = [nodes[starts[0]]], [], starts[0]
    while cur in out_edge:
        e = out_edge[cur]
        chain_edges.append(e)
        cur = e.to
        chain_nodes.append(nodes[cur])
    if len(chain_nodes) != len(nodes):
        return bad("有节点没连进这条链，或者连成了环")
    return Chain(chain_nodes, chain_edges), []
