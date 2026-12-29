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
