import type { ComponentProps, ReactNode } from 'react'
import type { ECharts } from 'echarts/core'
import EChartsReactCore from 'echarts-for-react/lib/core'
import { echarts } from './charts'
import { Card } from './ui'

type ChartOption = ComponentProps<typeof EChartsReactCore>['option']
type ChartEvents = ComponentProps<typeof EChartsReactCore>['onEvents']

// The only place that renders an ECharts instance, so every chart gets the same renderer, options mode and size.
// Charts with the same `group` share the axis pointer, so a cursor on one moves the others.
export function ChartFrame({ option, height = 250, onEvents, group }: { option: ChartOption; height?: number; onEvents?: ChartEvents; group?: string }) {
  const onChartReady = group ? (instance: ECharts) => { instance.group = group; echarts.connect(group) } : undefined
  return <EChartsReactCore echarts={echarts} option={option} style={{ height, width: '100%' }} notMerge onEvents={onEvents} onChartReady={onChartReady} />
}

// Card with the standard eyebrow/title heading; `note` is the small text on the right of the heading.
export function ChartCard({ className = 'detail-chart-card', eyebrow, title, note, children }: { className?: string; eyebrow: string; title: string; note?: ReactNode; children: ReactNode }) {
  return <Card className={className}>
    <div className="panel-heading"><div><p className="eyebrow">{eyebrow}</p><h2>{title}</h2></div>{note}</div>
    {children}
  </Card>
}
