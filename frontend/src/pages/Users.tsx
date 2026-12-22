import { ShieldCheck, UserPlus, Users as UsersIcon } from 'lucide-react'
import { motion } from 'motion/react'
import { useCallback, useEffect, useState } from 'react'
import { api, type User } from '../api'
import { PanelHeader } from '../components/Panels'
import { Card, Page, PageTitle, rise, useConfirm, useToast } from '../components/ui'
import { fieldCls } from './Settings'

/** Administrator-only user management. The backend enforces the role; this page only hides the UI. */
export function Users({ user }: { user: User }) {
  const [users, setUsers] = useState<User[]>([])
  const [nu, setNu] = useState({ username: '', password: '', role: 'user' as 'user' | 'admin' })
  const [uMsg, setUMsg] = useState('')
  const confirm = useConfirm()
  const toast = useToast()
  const load = useCallback(() => { api.users().then(setUsers).catch(() => {}) }, [])
  useEffect(load, [load])

  const create = async (e: React.FormEvent) => {
    e.preventDefault()
    try {
      await api.createUser(nu.username, nu.password, nu.role)
      setUMsg(`Created ${nu.username}`); toast({ tone: 'success', title: `Created ${nu.username}` })
      setNu({ username: '', password: '', role: 'user' }); load()
    } catch (e) { setUMsg((e as Error).message) }
  }
  const disable = async (u: User) => {
    if (!await confirm({ title: `Disable ${u.username}?`, body: 'Their sessions end immediately and they can no longer sign in. Their data is kept.', action: 'Disable', danger: true })) return
    try { await api.disableUser(u.id); toast({ tone: 'info', title: `${u.username} disabled` }); load() } catch (e) { setUMsg((e as Error).message) }
  }

  return (
    <Page className="space-y-4">
      <PageTitle title="Users" subtitle="Each user sees only their own runs, logs, approvals and memories." />
      <Card>
        <PanelHeader icon={UsersIcon} title={`${users.length} account${users.length === 1 ? '' : 's'}`} right={<span className="flex items-center gap-1 text-[11px] text-slate-500"><ShieldCheck size={11} />administrator only</span>} />
        <div className="overflow-x-auto p-4">
          <table className="w-full min-w-[420px] text-xs">
            <thead className="text-left text-slate-500"><tr><th className="pb-2">User</th><th>Role</th><th>Created</th><th /></tr></thead>
            <motion.tbody initial="hidden" animate="show" variants={{ show: { transition: { staggerChildren: 0.04 } } }}>
              {users.map((u) => (
                <motion.tr key={u.id} variants={rise} className="border-t border-white/5 text-slate-300">
                  <td className="py-2">
                    <span className="mr-2 inline-grid h-6 w-6 place-items-center rounded-full bg-mint-400/15 text-[10px] font-bold uppercase text-mint-200">{u.username[0]}</span>
                    {u.username}{u.id === user.id && <span className="ml-1 text-slate-500">(you)</span>}
                  </td>
                  <td>{u.role}</td><td>{new Date(u.created_at * 1000).toLocaleDateString()}</td>
                  <td className="text-right">
                    {u.disabled ? <span className="text-slate-500">disabled</span> : u.id !== user.id &&
                      <button onClick={() => disable(u)} className="text-rose-300 hover:underline">Disable</button>}
                  </td>
                </motion.tr>
              ))}
            </motion.tbody>
          </table>
          <form onSubmit={create} className="mt-4 flex flex-wrap gap-2 border-t border-white/5 pt-4">
            <input className={`${fieldCls} w-36`} placeholder="username" aria-label="New username" value={nu.username} onChange={(e) => setNu({ ...nu, username: e.target.value })} required />
            <input className={`${fieldCls} w-44`} type="password" placeholder="initial password" aria-label="Initial password" value={nu.password} onChange={(e) => setNu({ ...nu, password: e.target.value })} autoComplete="new-password" required />
            <select className={fieldCls} aria-label="Role" value={nu.role} onChange={(e) => setNu({ ...nu, role: e.target.value as 'user' | 'admin' })}>
              <option value="user">user</option><option value="admin">admin</option>
            </select>
            <button className="btn-glow inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold"><UserPlus size={12} />Add user</button>
          </form>
          {uMsg && <p className="mt-2 text-xs text-slate-300">{uMsg}</p>}
        </div>
      </Card>
    </Page>
  )
}
