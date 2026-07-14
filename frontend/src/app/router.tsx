import { lazy, Suspense, type ReactNode } from 'react'
import { Navigate, createHashRouter } from 'react-router-dom'
import { AppShell } from '@/components/layout/app-shell'

const OverviewPage = lazy(() => import('@/features/overview/overview-page').then((module) => ({ default: module.OverviewPage })))
const StrategiesPage = lazy(() => import('@/features/strategies').then((module) => ({ default: module.StrategiesPage })))
const StrategyDetailPage = lazy(() => import('@/features/strategies/strategy-detail-page').then((module) => ({ default: module.StrategyDetailPage })))
const ExperimentPage = lazy(() => import('@/features/experiments/experiment-page').then((module) => ({ default: module.ExperimentPage })))
const ExperimentTaskPage = lazy(() => import('@/features/experiments/experiment-task-page').then((module) => ({ default: module.ExperimentTaskPage })))
const DataPage = lazy(() => import('@/features/data').then((module) => ({ default: module.DataPage })))
const TasksPage = lazy(() => import('@/features/tasks/tasks-page').then((module) => ({ default: module.TasksPage })))
const ReportsPage = lazy(() => import('@/features/reports/reports-page').then((module) => ({ default: module.ReportsPage })))
const RiskWorkspacePage = lazy(() => import('@/features/risk/risk-workspace-page').then((module) => ({ default: module.RiskWorkspacePage })))
const RiskReportDetailPage = lazy(() => import('@/features/risk/risk-report-detail-page').then((module) => ({ default: module.RiskReportDetailPage })))
const ReportDetailPage = lazy(() => import('@/features/reports/report-detail-page').then((module) => ({ default: module.ReportDetailPage })))
const SettingsPage = lazy(() => import('@/features/settings/settings-page').then((module) => ({ default: module.SettingsPage })))
const ThemeCenterPage = lazy(() => import('@/features/themes/theme-center-page').then((module) => ({ default: module.ThemeCenterPage })))
const NotFoundPage = lazy(() => import('@/features/not-found-page').then((module) => ({ default: module.NotFoundPage })))

function route(element: ReactNode) {
  return <Suspense fallback={<div className="grid min-h-[45vh] place-items-center"><div className="size-6 animate-spin rounded-full border-2 border-primary border-r-transparent" aria-label="正在加载页面" /></div>}>{element}</Suspense>
}

export const router = createHashRouter([
  {
    path: '/',
    element: <AppShell />,
    children: [
      { index: true, element: <Navigate to="/overview" replace /> },
      { path: 'overview', element: route(<OverviewPage />) },
      { path: 'strategies', element: route(<StrategiesPage />) },
      { path: 'strategies/:strategyId', element: route(<StrategyDetailPage />) },
      { path: 'experiments/new', element: route(<ExperimentPage />) },
      { path: 'experiments/:taskId', element: route(<ExperimentTaskPage />) },
      { path: 'data', element: route(<DataPage />) },
      { path: 'tasks', element: route(<TasksPage />) },
      { path: 'reports', element: route(<ReportsPage />) },
      { path: 'reports/detail', element: route(<ReportDetailPage />) },
      { path: 'risk', element: route(<RiskWorkspacePage />) },
      { path: 'risk/reports/detail', element: route(<RiskReportDetailPage />) },
      { path: 'themes', element: route(<ThemeCenterPage />) },
      { path: 'settings', element: route(<SettingsPage />) },
      { path: '*', element: route(<NotFoundPage />) },
    ],
  },
])
