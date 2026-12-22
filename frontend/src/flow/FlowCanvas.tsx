import {
  Background, BackgroundVariant, Controls, MiniMap, Panel, ReactFlow, type Node, type NodeChangeset,
} from '@xyflow/react'
import '@xyflow/react/dist/style.css'
import { LayoutGrid } from 'lucide-react'
import { useEffect, useMemo, useRef, useState } from 'react'
import { agentColor, type Agent, type Run } from '../api'
import type { NodeStatus } from '../status'
import { AgentNode } from './AgentNode'
import { FlowEdge } from './FlowEdge'
import { buildFlow, type AgentNodeData } from './flowModel'

const nodeTypes = { agent: AgentNode }
const edgeTypes = { flow: FlowEdge }

export function FlowCanvas({ agents, run, statuses, selected, onSelect }: {
  agents: Agent[]; run: Run | null; statuses: Record<string, NodeStatus>; selected: string | null; onSelect: (id: string) => void
}) {
  const model = useMemo(() => buildFlow(agents, run, statuses, selected), [agents, run, statuses, selected])
  const [nodes, setNodes] = useState<Node<AgentNodeData>[]>(model.nodes)
  const dragged = useRef(new Set<string>())
  const [layoutKey, setLayoutKey] = useState(0)

  // keep user-dragged positions; take everything else (data, new nodes) from the real run model
  useEffect(() => {
    setNodes((prev) => {
      const old = new Map(prev.map((n) => [n.id, n]))
      return model.nodes.map((n) => {
        const p = old.get(n.id)
        return p ? { ...p, data: n.data, position: dragged.current.has(n.id) ? p.position : n.position } : n
      })
    })
  }, [model.nodes])

  const onNodesChange = (changes: NodeChangeset<Node<AgentNodeData>>) => {
    for (const c of changes) if (c.type === 'position' && c.dragging) dragged.current.add(c.id)
    setNodes((ns) => changes.applyTo(ns))
  }

  // React Flow fits on mount; remount when the panel width changes noticeably so the graph stays in view
  const box = useRef<HTMLDivElement>(null)
  const [width, setWidth] = useState(1000)
  useEffect(() => {
    const el = box.current
    if (!el) return
    let t: ReturnType<typeof setTimeout> | undefined
    const ro = new ResizeObserver(([e]) => { clearTimeout(t); t = setTimeout(() => setWidth(e.contentRect.width), 120) })
    ro.observe(el)
    return () => { clearTimeout(t); ro.disconnect() }
  }, [])
  const resetLayout = () => {
    dragged.current.clear()
    setNodes(model.nodes)
    setLayoutKey((k) => k + 1)
  }

  return (
    <div ref={box} className="h-full w-full" data-testid="flow-canvas">
      <ReactFlow
        key={`${Math.round(width / 40)}-${layoutKey}-${model.nodes.length}`}
        nodes={nodes} edges={model.edges} nodeTypes={nodeTypes} edgeTypes={edgeTypes}
        onNodesChange={onNodesChange} onNodeClick={(_, n) => onSelect(n.id)}
        fitView fitViewOptions={{ padding: 0.08 }} proOptions={{ hideAttribution: true }}
        nodesConnectable={false} minZoom={0.12} maxZoom={1.6} style={{ background: 'transparent' }}
      >
        <Background variant={BackgroundVariant.Dots} gap={20} size={1.2} color="rgba(124,237,196,0.13)" />
        <Controls showInteractive={false} position="bottom-right" />
        {width >= 640 && (
          <MiniMap pannable zoomable position="bottom-left" nodeColor={(n) => agentColor(n.id)} nodeStrokeWidth={0} nodeBorderRadius={6}
            maskColor="rgba(2,8,7,0.7)" style={{ width: 150, height: 90 }} />
        )}
        <Panel position="top-right">
          <button onClick={resetLayout} title="Reset layout and fit to view"
            className="inline-flex items-center gap-1 rounded-lg border border-white/10 bg-ink-900/80 px-2 py-1 text-[11px] text-slate-300 backdrop-blur hover:border-mint-400/40 hover:text-mint-200">
            <LayoutGrid size={12} /> Reset layout
          </button>
        </Panel>
      </ReactFlow>
    </div>
  )
}
