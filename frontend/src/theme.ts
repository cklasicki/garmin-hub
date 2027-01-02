export type ColorToken = 'bg' | 'surface' | 'surface-hover' | 'border' | 'border-soft' | 'border-strong' | 'text' | 'text-muted' | 'accent' | 'accent-strong' | 'accent-light' | 'accent-soft' | 'on-accent' | 'amber' | 'amber-border' | 'amber-tint' | 'amber-soft' | 'red' | 'red-soft' | 'info' | 'info-border' | 'info-tint' | 'info-soft' | 'chart-rose' | 'actual-bg' | 'actual-border' | 'zone-1' | 'zone-2' | 'zone-3' | 'zone-4' | 'zone-5' | 'chart-violet'

// Reads a palette token defined as --color-<token> in index.css, so chart
// options and the stylesheet share one source of colors.
export function color(token: ColorToken): string {
  return getComputedStyle(document.documentElement).getPropertyValue(`--color-${token}`).trim()
}
