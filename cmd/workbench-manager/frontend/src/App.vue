<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import {
  AlertTriangle,
  CheckCircle2,
  FileText,
  Play,
  RefreshCw,
  RotateCcw,
  Server,
  Settings,
  ShieldAlert,
  Square,
  Terminal,
  Zap,
} from '@lucide/vue'
import { Alert, AlertDescription, AlertTitle } from './components/ui/alert'
import { Badge } from './components/ui/badge'
import { Button } from './components/ui/button'
import {
  Card,
  CardContent,
  CardDescription,
  CardFooter,
  CardHeader,
  CardTitle,
} from './components/ui/card'
import { Textarea } from './components/ui/textarea'

const status = ref(null)
const logs = ref([])
const configText = ref('')
const selected = ref('backend')
const busy = ref('')
const error = ref('')
const notice = ref('')
let timer = 0

const selectedService = computed(() =>
  status.value?.services?.find((service) => service.name === selected.value) || null,
)

onMounted(async () => {
  await Promise.allSettled([refreshStatus(), refreshConfig()])
  await refreshLogs()
  timer = window.setInterval(async () => {
    await refreshStatus()
    await refreshLogs()
  }, 1000)
})

onBeforeUnmount(() => {
  if (timer) window.clearInterval(timer)
})

function serviceByName(name) {
  return status.value?.services?.find((service) => service.name === name) || null
}

function serviceDescription(name) {
  return {
    backend: 'API 服务',
    collector: 'L1 行情采集',
    frontend: '前端工作台',
  }[name] || name
}

async function call(method, ...args) {
  const api = await waitForAPI()
  if (!api || !api[method]) {
    throw new Error('Wails runtime is not ready. Please run the desktop executable.')
  }
  return api[method](...args)
}

async function waitForAPI() {
  const started = Date.now()
  while (Date.now() - started < 5000) {
    const api = window.go?.main?.App
    if (api) return api
    await new Promise((resolve) => window.setTimeout(resolve, 50))
  }
  return null
}

async function withBusy(label, task) {
  busy.value = label
  error.value = ''
  notice.value = ''
  try {
    const result = await task()
    if (result) notice.value = result
  } catch (err) {
    error.value = err?.message || String(err)
  } finally {
    busy.value = ''
  }
}

async function refreshStatus() {
  try {
    status.value = await call('GetStatus')
  } catch (err) {
    error.value = err?.message || String(err)
  }
}

async function refreshLogs() {
  try {
    logs.value = await call('GetLogs', selected.value)
  } catch (err) {
    error.value = err?.message || String(err)
  }
}

async function refreshConfig() {
  configText.value = await call('GetConfigText')
}

async function startAll() {
  await withBusy('start-all', async () => {
    await call('StartAll')
    await refreshStatus()
    return '已发送启动全部服务命令。'
  })
}

async function stopAll() {
  await withBusy('stop-all', async () => {
    await call('StopAll')
    await refreshStatus()
    return '已停止管理器启动的服务。'
  })
}

async function restartAll() {
  await withBusy('restart-all', async () => {
    await call('RestartAll')
    await refreshStatus()
    return '已重启全部服务。'
  })
}

async function forceRestartAll() {
  await withBusy('force-restart-all', async () => {
    await call('ForceRestartAll')
    await refreshStatus()
    return '已终止端口占用并重启全部服务。'
  })
}

async function startService(name) {
  await withBusy(`start-${name}`, async () => {
    await call('StartService', name)
    await refreshStatus()
    const state = serviceByName(name)?.state
    if (state === 'external-port-open') {
      return `${name} 端口已打开，按外部运行处理；管理器不会停止该外部进程。`
    }
    return `${name} 已启动。`
  })
}

async function forceStartService(name) {
  await withBusy(`force-start-${name}`, async () => {
    await call('ForceStartService', name)
    await refreshStatus()
    return `${name} 已终止端口占用并启动。`
  })
}

async function stopService(name) {
  await withBusy(`stop-${name}`, async () => {
    await call('StopService', name)
    await refreshStatus()
    return `${name} 已停止。`
  })
}

async function restartService(name) {
  await withBusy(`restart-${name}`, async () => {
    await call('RestartService', name)
    await refreshStatus()
    return `${name} 已重启。`
  })
}

async function forceRestartService(name) {
  await withBusy(`force-restart-${name}`, async () => {
    await call('ForceRestartService', name)
    await refreshStatus()
    return `${name} 已终止端口占用并重启。`
  })
}

async function saveConfig() {
  await withBusy('save-config', async () => {
    await call('SaveConfigText', configText.value)
    await refreshStatus()
    await refreshConfig()
    return '配置已保存；已运行的服务需要重启后使用新配置。'
  })
}

function stateLabel(state) {
  const labels = {
    running: '运行中',
    stopped: '已停止',
    disabled: '已禁用',
    'external-port-open': '端口被占用',
  }
  return labels[state] || state || '未知'
}

function badgeVariant(state) {
  return {
    running: 'success',
    stopped: 'secondary',
    disabled: 'outline',
    'external-port-open': 'warning',
  }[state] || 'secondary'
}
</script>

<template>
  <main class="shell">
    <Card class="topbar">
      <CardHeader class="topbar-title">
        <CardDescription>Liang Control</CardDescription>
        <CardTitle>工作台管理器</CardTitle>
      </CardHeader>
      <CardContent class="top-actions">
        <Button :disabled="!!busy" @click="startAll">
          <Play class="icon" />
          启动全部
        </Button>
        <Button variant="secondary" :disabled="!!busy" @click="stopAll">
          <Square class="icon" />
          停止全部
        </Button>
        <Button variant="outline" :disabled="!!busy" @click="restartAll">
          <RotateCcw class="icon" />
          重启全部
        </Button>
      </CardContent>
    </Card>

    <Alert v-if="error" variant="destructive">
      <AlertTriangle class="alert-icon" />
      <AlertTitle>操作失败</AlertTitle>
      <AlertDescription>{{ error }}</AlertDescription>
    </Alert>
    <Alert v-if="notice">
      <CheckCircle2 class="alert-icon" />
      <AlertTitle>状态更新</AlertTitle>
      <AlertDescription>{{ notice }}</AlertDescription>
    </Alert>

    <section class="grid">
      <aside class="services">
        <Card class="side-section">
          <CardHeader>
            <CardDescription>服务</CardDescription>
            <CardTitle>进程状态</CardTitle>
          </CardHeader>
        </Card>

        <Card
          v-for="service in status?.services || []"
          :key="service.name"
          class="service-card"
          :class="{ selected: selected === service.name }"
          @click="selected = service.name; refreshLogs()"
        >
          <CardHeader class="service-head">
            <div>
              <CardDescription>{{ serviceDescription(service.name) }}</CardDescription>
              <CardTitle class="service-url">{{ service.url }}</CardTitle>
            </div>
            <Badge :variant="badgeVariant(service.state)">
              {{ stateLabel(service.state) }}
            </Badge>
          </CardHeader>

          <CardContent>
            <dl class="meta">
              <div>
                <dt>PID</dt>
                <dd>{{ service.pid || '-' }}</dd>
              </div>
              <div>
                <dt>运行时长</dt>
                <dd>{{ service.uptime || '-' }}</dd>
              </div>
              <div>
                <dt>端口</dt>
                <dd>{{ service.host }}:{{ service.port }}</dd>
              </div>
              <div>
                <dt>占用 PID</dt>
                <dd>{{ service.portPid || '-' }}</dd>
              </div>
            </dl>
            <p v-if="service.lastError" class="last-error">{{ service.lastError }}</p>
          </CardContent>

          <CardFooter class="card-actions">
            <Button size="sm" :disabled="!!busy || service.state === 'running'" @click.stop="startService(service.name)">
              <Play class="icon" />
              启动
            </Button>
            <Button
              size="sm"
              variant="secondary"
              :disabled="!!busy || service.state !== 'running'"
              @click.stop="stopService(service.name)"
            >
              <Square class="icon" />
              停止
            </Button>
            <Button size="sm" variant="outline" :disabled="!!busy" @click.stop="restartService(service.name)">
              <RefreshCw class="icon" />
              重启
            </Button>
          </CardFooter>
        </Card>

        <Card class="info-card">
          <CardHeader>
            <CardDescription>访问地址</CardDescription>
            <CardTitle>Endpoints</CardTitle>
          </CardHeader>
          <CardContent class="links">
            <a :href="status?.frontendUrl" target="_blank"><Server class="icon" />{{ status?.frontendUrl || '-' }}</a>
            <a :href="`${status?.backendUrl}/api/health`" target="_blank">
              <Settings class="icon" />{{ status?.backendUrl || '-' }}/api/health
            </a>
            <p class="path"><FileText class="icon" />{{ status?.configPath }}</p>
          </CardContent>
        </Card>
      </aside>

      <section class="workspace">
        <Card class="danger-card">
          <CardHeader class="danger-head">
            <div>
              <CardDescription>危险操作</CardDescription>
              <CardTitle><ShieldAlert class="title-icon" />端口占用处理</CardTitle>
            </div>
            <div class="danger-actions">
              <Button variant="destructive" size="sm" :disabled="!!busy" @click="forceRestartAll">
                <Zap class="icon" />
                终止占用并重启全部
              </Button>
              <Button
                variant="destructive"
                size="sm"
                :disabled="!!busy || !selectedService || selectedService.state === 'running'"
                @click="forceStartService(selected)"
              >
                终止当前占用并启动
              </Button>
              <Button variant="outline" size="sm" :disabled="!!busy || !selectedService" @click="forceRestartService(selected)">
                强制重启当前
              </Button>
            </div>
          </CardHeader>
        </Card>

        <Card class="logs-card">
          <CardHeader class="panel-head">
            <div>
              <CardDescription>实时输出</CardDescription>
              <CardTitle><Terminal class="title-icon" />{{ selectedService?.name || selected }} logs</CardTitle>
            </div>
            <Button variant="outline" size="sm" :disabled="!!busy" @click="refreshLogs">
              <RefreshCw class="icon" />
              刷新日志
            </Button>
          </CardHeader>
          <CardContent>
            <pre class="logs"><span v-for="(line, index) in logs" :key="index">{{ line }}&#10;</span></pre>
          </CardContent>
        </Card>

        <Card class="config-card">
          <CardHeader class="panel-head">
            <div>
              <CardDescription>TOML 配置</CardDescription>
              <CardTitle><FileText class="title-icon" />config.toml</CardTitle>
            </div>
            <div class="inline-actions">
              <Button variant="outline" size="sm" :disabled="!!busy" @click="refreshConfig">重新读取</Button>
              <Button size="sm" :disabled="!!busy" @click="saveConfig">保存配置</Button>
            </div>
          </CardHeader>
          <CardContent>
            <Textarea v-model="configText" spellcheck="false" class="config-textarea" />
          </CardContent>
        </Card>
      </section>
    </section>
  </main>
</template>
