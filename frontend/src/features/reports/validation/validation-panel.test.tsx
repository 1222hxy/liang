import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { TooltipProvider } from '@/components/ui/tooltip'
import { validationSchema } from '@/schemas'
import { CostSensitivityCurves } from './cost-curves'
import { MonteCarloDistribution } from './montecarlo-distribution'
import { heatColor, ParameterHeatmap } from './param-heatmap'
import { ValidationScorecard } from './scorecard'
import { ValidationPanel } from './validation-panel'
import { WalkForwardFolds } from './walkforward-folds'

vi.mock('recharts', () => {
  const Container = ({ children }: { children?: React.ReactNode }) => <div>{children}</div>
  return {
    Bar: Container,
    BarChart: Container,
    CartesianGrid: () => null,
    Legend: () => null,
    Line: () => null,
    LineChart: Container,
    ReferenceDot: () => null,
    ReferenceLine: () => null,
    ResponsiveContainer: Container,
    Tooltip: () => null,
    XAxis: () => null,
    YAxis: () => null,
  }
})

const evidence = validationSchema.parse({
  config: { folds: 2, monteCarloIterations: 40, monteCarloSeed: 17 },
  costSensitivity: { curves: [{ axis: 'fee', sharpe: [1.2, 0.8], totalReturn: [0.1, 0.06], x: [1, 2] }] },
  method: 'walk-forward+montecarlo',
  monteCarlo: { iterations: 40, methods: { blockBootstrap: { histograms: { totalReturn: { bins: [-0.1, 0, 0.1], counts: [4, 6] } }, totalReturn: { p05: -0.08, p50: 0.04, p95: 0.12 } } }, seed: 17 },
  overfitting: { deflatedSharpe: 0.86, pbo: 0.12, trials: 9 },
  paramSensitivity: { axes: ['emaFast', 'emaSlow'], grid: [{ coords: [0, 0], params: { emaFast: 8, emaSlow: 21 }, value: -0.2 }, { coords: [0, 1], params: { emaFast: 8, emaSlow: 26 }, value: 0.7 }], metric: 'sharpeRatio', plateauScore: 0.78, shape: [1, 2] },
  trials: 9,
  walkForward: { folds: [{ foldIndex: 0, is: { sharpeRatio: 1.1 }, isRange: [1_700_000_000, 1_700_003_600], oos: { sharpeRatio: 0.7 }, oosRange: [1_700_007_200, 1_700_010_800], params: { emaFast: 8 } }], isMetric: 'sharpeRatio', oosConsistency: 0.75, window: 'rolling' },
})

function renderWithTooltips(node: React.ReactNode) {
  return render(<TooltipProvider>{node}</TooltipProvider>)
}

describe('validation evidence workspace', () => {
  it('renders explained scorecards from backend metrics', () => {
    renderWithTooltips(<ValidationScorecard validation={evidence} />)
    expect(screen.getByLabelText('稳健性评分卡')).toHaveTextContent('86.00%')
    expect(screen.getByLabelText('稳健性评分卡')).toHaveTextContent('12.00%')
    expect(screen.getByRole('button', { name: '解释 DSR' })).toBeInTheDocument()
  })

  it('renders walk-forward IS/OOS values and selected parameters', () => {
    render(<WalkForwardFolds walkForward={evidence.walkForward!} />)
    expect(screen.getByText('Walk-forward 折验证')).toBeInTheDocument()
    expect(screen.getByText('emaFast=8')).toBeInTheDocument()
    expect(screen.getByLabelText('样本内外指标对比')).toBeInTheDocument()
  })

  it('renders the two-axis parameter heatmap with divergent semantic colors', () => {
    renderWithTooltips(<ParameterHeatmap sensitivity={evidence.paramSensitivity!} />)
    expect(screen.getByLabelText('双参数敏感性热图')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /emaFast=8.*emaSlow=26/ })).toBeInTheDocument()
    expect(heatColor(0.7, 1)).toContain('var(--success)')
    expect(heatColor(-0.2, 1)).toContain('var(--destructive)')
  })

  it('renders Monte Carlo quantiles and the returned histogram', () => {
    render(<MonteCarloDistribution monteCarlo={evidence.monteCarlo!} />)
    expect(screen.getByText('Monte Carlo 分布')).toBeInTheDocument()
    expect(screen.getByText('4.00%')).toBeInTheDocument()
    expect(screen.getByLabelText('Monte Carlo 直方图')).toBeInTheDocument()
  })

  it('renders every returned cost curve and marks its baseline', () => {
    render(<CostSensitivityCurves curves={evidence.costSensitivity!.curves} />)
    expect(screen.getByText('成本敏感性')).toBeInTheDocument()
    expect(screen.getByLabelText('手续费倍数敏感性曲线')).toBeInTheDocument()
  })

  it('keeps empty and partial validation reports actionable', async () => {
    const user = userEvent.setup()
    const onRun = vi.fn()
    const { rerender } = renderWithTooltips(<ValidationPanel validation={null} onRun={onRun} />)
    await user.click(screen.getByRole('button', { name: '运行稳健性验证' }))
    expect(onRun).toHaveBeenCalledTimes(1)

    rerender(<TooltipProvider><ValidationPanel validation={{ overfitting: { pbo: 0.2 }, unknownBlock: { version: 2 } }} /></TooltipProvider>)
    expect(screen.getByText('稳健性验证证据')).toBeInTheDocument()
    expect(screen.getByText('20.00%')).toBeInTheDocument()
  })
})
