import * as echarts from 'echarts/core'
import { BarChart, LineChart } from 'echarts/charts'
import { GridComponent, LegendComponent, TooltipComponent } from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'
import { color } from '../theme'
import type { ColorToken } from '../theme'

// Single registration of the ECharts parts used by the app.
echarts.use([LineChart, BarChart, GridComponent, LegendComponent, TooltipComponent, CanvasRenderer])
export { echarts }

// One colour per metric, the same on every page. Several series of one metric may use shades of it.
export const METRIC_COLOR = {
  distance: 'accent',
  load: 'amber',
  ratio: 'chart-violet',
  efficiency: 'accent',
  hrv: 'accent',
  speed: 'info',
  heartRate: 'chart-rose',
  sleep: 'info',
  stress: 'chart-rose',
} as const satisfies Record<string, ColorToken>

// Colours and label styles are read from the stylesheet at call time, so these are functions, not constants.
export const tooltipStyle = () => ({
  trigger: 'axis' as const, backgroundColor: color('text'), borderWidth: 0, textStyle: { color: color('surface') },
})
export const tickLabel = (extra: Record<string, unknown> = {}) => ({ color: color('text-muted'), fontSize: 12, ...extra })
export const gridLine = () => ({ lineStyle: { color: color('border-soft') } })
export const axisLine = () => ({ lineStyle: { color: color('border') } })

export function categoryAxis(data: string[], extra: Record<string, unknown> = {}) {
  return { type: 'category' as const, data, axisLabel: tickLabel({ hideOverlap: true, ...extra }) }
}
export function valueAxis(name: string, extra: Record<string, unknown> = {}) {
  return { type: 'value' as const, name, axisLabel: tickLabel(), splitLine: gridLine(), ...extra }
}
// Plain chart grid shared by the single-axis charts on the analysis pages.
export const plainGrid = { top: 18, left: 48, right: 16, bottom: 30 }
