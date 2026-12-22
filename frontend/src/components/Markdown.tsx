import { Fragment, type ReactNode } from 'react'

/** Small, dependency-free Markdown renderer (no raw HTML, so model output cannot inject markup). */
function inline(text: string, key: string): ReactNode[] {
  const out: ReactNode[] = []
  // links: https only (no javascript:, data: or plain-http targets); bare https URLs are linked too
  const re = /(`[^`]+`|\*\*[^*]+\*\*|\[[^\]]+\]\(https:\/\/[^)\s]+\)|https:\/\/[^\s)<>\]]+[^\s)<>\].,;:])/g
  let last = 0
  let m: RegExpExecArray | null
  let i = 0
  while ((m = re.exec(text))) {
    if (m.index > last) out.push(text.slice(last, m.index))
    const t = m[0]
    const k = `${key}-${i++}`
    if (t.startsWith('`')) {
      out.push(<code key={k} className="rounded bg-ink-700/80 px-1.5 py-0.5 font-mono text-[0.85em] text-teal-200">{t.slice(1, -1)}</code>)
    } else if (t.startsWith('**')) {
      out.push(<strong key={k} className="font-semibold text-white">{t.slice(2, -2)}</strong>)
    } else {
      const [, label, href] = /\[([^\]]+)\]\(([^)]+)\)/.exec(t) ?? [t, t, t]
      out.push(<a key={k} href={href} target="_blank" rel="noopener noreferrer nofollow" referrerPolicy="no-referrer" className="break-all text-cyan-300 underline underline-offset-2">{label}</a>)
    }
    last = m.index + t.length
  }
  if (last < text.length) out.push(text.slice(last))
  return out
}

export function Markdown({ text }: { text: string }) {
  const lines = text.replace(/\r\n/g, '\n').split('\n')
  const blocks: ReactNode[] = []
  let i = 0
  let n = 0
  while (i < lines.length) {
    const line = lines[i]
    const key = `b${n++}`
    if (line.trim().startsWith('```')) {
      const lang = line.trim().slice(3)
      const buf: string[] = []
      i++
      while (i < lines.length && !lines[i].trim().startsWith('```')) buf.push(lines[i++])
      i++
      blocks.push(
        <div key={key} className="my-3 overflow-hidden rounded-lg border border-white/5 bg-ink-950/80">
          {lang && <div className="border-b border-white/5 px-3 py-1 text-[10px] uppercase tracking-wider text-slate-500">{lang}</div>}
          <pre className="scroll-thin overflow-x-auto p-3 font-mono text-xs leading-relaxed text-slate-200">{buf.join('\n')}</pre>
        </div>,
      )
      continue
    }
    const h = /^(#{1,4})\s+(.*)$/.exec(line)
    if (h) {
      const size = ['text-lg', 'text-base', 'text-sm', 'text-sm'][h[1].length - 1]
      blocks.push(<div key={key} className={`${size} mt-4 mb-2 font-semibold text-white`}>{inline(h[2], key)}</div>)
      i++
      continue
    }
    if (/^\s*([-*]|\d+\.)\s+/.test(line)) {
      const ordered = /^\s*\d+\./.test(line)
      const items: string[] = []
      while (i < lines.length && /^\s*([-*]|\d+\.)\s+/.test(lines[i])) {
        items.push(lines[i].replace(/^\s*([-*]|\d+\.)\s+/, ''))
        i++
      }
      const L = ordered ? 'ol' : 'ul'
      blocks.push(
        <L key={key} className={`my-2 space-y-1 pl-5 ${ordered ? 'list-decimal' : 'list-disc'} marker:text-mint-400`}>
          {items.map((it, j) => <li key={j}>{inline(it, `${key}-${j}`)}</li>)}
        </L>,
      )
      continue
    }
    if (/^\s*---+\s*$/.test(line)) {
      blocks.push(<hr key={key} className="my-4 border-white/10" />)
      i++
      continue
    }
    if (!line.trim()) { i++; continue }
    const para: string[] = []
    while (i < lines.length && lines[i].trim() && !/^(#{1,4}\s|```|\s*([-*]|\d+\.)\s+)/.test(lines[i])) para.push(lines[i++])
    blocks.push(
      <p key={key} className="my-2 leading-relaxed">
        {para.map((p, j) => <Fragment key={j}>{j > 0 && <br />}{inline(p, `${key}-${j}`)}</Fragment>)}
      </p>,
    )
  }
  return <div className="text-sm text-slate-300">{blocks}</div>
}
