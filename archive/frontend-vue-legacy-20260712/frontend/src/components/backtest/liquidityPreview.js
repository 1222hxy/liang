export const LIQUIDITY_PRESETS = {
  conservative: {
    label: '保守',
    description: '更细路径、更低参与率和更厚外部排队。',
    values: {
      pathMode: 'dual_scenario',
      pulseCount: 32,
      seed: 17,
      barParticipation: 0.01,
      pulseParticipation: 0.05,
      sideParticipation: 0.05,
      orderParticipation: 0.01,
      queueMultiplier: 2,
      spreadBps: 5,
      impactEta: 0.0015,
      impactGamma: 1.5,
    },
  },
  balanced: {
    label: '均衡',
    description: '双路径评估，适中的共享容量和排队假设。',
    values: {
      pathMode: 'dual_scenario',
      pulseCount: 24,
      seed: 17,
      barParticipation: 0.02,
      pulseParticipation: 0.1,
      sideParticipation: 0.1,
      orderParticipation: 0.02,
      queueMultiplier: 1,
      spreadBps: 3,
      impactEta: 0.001,
      impactGamma: 1.25,
    },
  },
  permissive: {
    label: '宽松',
    description: '较少 pulse、较高参与率和更轻排队。',
    values: {
      pathMode: 'seeded_path',
      pulseCount: 16,
      seed: 17,
      barParticipation: 0.05,
      pulseParticipation: 0.2,
      sideParticipation: 0.2,
      orderParticipation: 0.05,
      queueMultiplier: 0.5,
      spreadBps: 2,
      impactEta: 0.0005,
      impactGamma: 1,
    },
  },
}

export function createLiquidityPreviewConfig(preset = 'balanced') {
  return {
    preset,
    ...LIQUIDITY_PRESETS[preset].values,
  }
}

export const LIQUIDITY_AUDIT_PREVIEW = {
  preview: true,
  model: {
    fidelity: 'bar-shared-liquidity',
    pathScenario: 'O -> H -> L -> C',
    pulseCount: 24,
    barParticipation: 0.02,
    queueModel: 'rolling-volume-density',
  },
  summary: {
    barCapacity: 20,
    consumed: 8,
    utilization: 0.4,
    makerQty: 8,
    takerQty: 0,
    partialFillCount: 1,
  },
  capacities: [
    { id: 'bar', label: 'Bar 总容量', used: 8, total: 20 },
    { id: 'pulse', label: '当前 Pulse', used: 8, total: 12 },
    { id: 'side', label: '主动卖出侧', used: 8, total: 8 },
  ],
  pulses: [
    { id: 'gap', ts: '09:30:00', from: 100.0, to: 98.8, volume: 0, side: 'gap', capacity: 0 },
    { id: 'p01', ts: '09:30:12', from: 98.8, to: 99.4, volume: 190, side: 'buy', capacity: 3.8 },
    { id: 'p02', ts: '09:30:29', from: 99.4, to: 97.2, volume: 240, side: 'sell', capacity: 4.8 },
    { id: 'p03', ts: '09:30:47', from: 97.2, to: 95.0, volume: 120, side: 'sell', capacity: 8 },
    { id: 'p04', ts: '09:31:08', from: 95.0, to: 96.4, volume: 210, side: 'buy', capacity: 4.2 },
    { id: 'p05', ts: '09:31:31', from: 96.4, to: 96.0, volume: 240, side: 'sell', capacity: 4.8 },
  ],
  selectedPulseId: 'p03',
  queues: [
    {
      side: 'BUY',
      price: 95,
      externalAheadBefore: 3,
      externalAheadAfter: 0,
      orders: [
        { orderId: 'A', sequence: 101, requested: 5, filled: 5, remaining: 0, status: 'FILLED' },
        { orderId: 'B', sequence: 102, requested: 7, filled: 3, remaining: 4, status: 'PARTIALLY_FILLED' },
      ],
    },
  ],
  fills: [
    {
      fillId: 'fill-A-1',
      pulseId: 'p03',
      orderId: 'A',
      price: 95,
      qty: 5,
      liquidity: 'maker',
      reason: 'passive_trade',
      queueBefore: 0,
      queueAfter: 0,
      capacityBefore: 8,
      capacityAfter: 3,
    },
    {
      fillId: 'fill-B-1',
      pulseId: 'p03',
      orderId: 'B',
      price: 95,
      qty: 3,
      liquidity: 'maker',
      reason: 'passive_trade',
      queueBefore: 0,
      queueAfter: 0,
      capacityBefore: 3,
      capacityAfter: 0,
    },
  ],
}
