import type { ButtonHTMLAttributes, HTMLAttributes, ReactNode } from 'react'

type ButtonProps = ButtonHTMLAttributes<HTMLButtonElement> & { variant?: 'primary' | 'outline' | 'ghost' }
export function Button({ variant = 'primary', className = '', ...props }: ButtonProps) {
  return <button className={`ui-button ui-button-${variant} transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-500 ${className}`} {...props} />
}
export function Card({ className = '', children, ...props }: HTMLAttributes<HTMLElement> & { children: ReactNode }) {
  return <section className={`ui-card bg-white ${className}`} {...props}>{children}</section>
}
export function Badge({ className = '', tone = 'neutral', children }: { className?: string; tone?: 'neutral' | 'green' | 'blue' | 'amber'; children: ReactNode }) {
  return <span className={`ui-badge badge-${tone} ${className}`}>{children}</span>
}

export function ErrorState({ error, retry }: { error: string; retry?: () => void }) {
  return <Card className="error-state"><span className="error-mark">!</span><div><strong>Nie udało się wczytać danych</strong><p>{error}</p>{retry && <Button variant="outline" onClick={retry}>Spróbuj ponownie</Button>}</div></Card>
}
export function EmptyState({ title, text }: { title: string; text: string }) {
  return <div className="empty-state"><span className="empty-mark">◌</span><strong>{title}</strong><p>{text}</p></div>
}
export function PageHeader({ title, subtitle, action }: { title: string; subtitle: string; action?: ReactNode }) {
  return <div className="page-heading"><div><p className="eyebrow">GARMIN TRAINING DATA HUB</p><h1>{title}</h1><p className="lede">{subtitle}</p></div>{action}</div>
}
export function MetricCard({ label, value, note, icon, tone }: { label: string; value: string; note: string; icon: string; tone?: 'dark' }) {
  return <Card className={`metric-card ${tone === 'dark' ? 'metric-primary' : ''}`}><span className="metric-label">{label}</span><strong className="metric-value">{value}</strong><span className="metric-note">{note}</span><span className="metric-icon" aria-hidden="true">{icon}</span></Card>
}
