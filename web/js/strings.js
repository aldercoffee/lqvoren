// The interface's shared words, in English like the rest of the source (Chinese: i18n-zh.js).
const strings = {
  app: { title: 'lqvoren' },
  nav: { run: 'Run', monitor: 'Monitor', requests: 'Requests', stats: 'Statistics', models: 'Models', profiles: 'Profiles', api: 'API', remote: 'Remote access', plugins: 'Plugins', logs: 'Logs', settings: 'Settings', about: 'About' },
  state: {
    stopped: 'Stopped', starting: 'Starting', loading: 'Loading the model', running: 'Running', busy: 'Handling requests',
    unloaded: 'Standing by (not loaded)', stopping: 'Stopping', error: 'Error', external: 'External instance',
  },
  stateIcon: {
    stopped: 'power_settings_new', starting: 'hourglass_top', loading: 'downloading', running: 'check_circle',
    busy: 'bolt', unloaded: 'bedtime', stopping: 'hourglass_bottom', error: 'error', external: 'link',
  },
  run: {
    start: 'Start', stop: 'Stop', restart: 'Restart', startWith: 'Start with another profile', noModel: 'No model chosen',
    noModelHint: 'Pick a .basalt model pack on the Models page, or in the parameters below.', toModels: 'Choose or download a model',
    port: 'Port', version: 'Basalt', profile: 'Profile', uptime: 'Uptime', requests: 'Requests', inflight: 'In flight',
    decode: 'Generation speed', prefill: 'Prompt speed', pending: 'Parameters changed: restart to apply', applyRestart: 'Restart to apply',
    pendingEngine: 'The running server has not changed; restart only if you want to switch to this engine',
    pendingNotReady: 'The running server has not changed. To switch to this engine, first fill in what it needs below',
    commonParams: 'Common parameters', estimate: 'VRAM estimate', openMonitor: 'Open monitor', openWebui: 'Open web UI', copyApi: 'Copy API address',
    viewLogs: 'View logs', stats: 'Statistics page', stopExternal: 'End this process', externalHint: 'This engine was not started by lqvoren.', leftoverHint: 'An earlier lqvoren started this engine and was closed without stopping it (a crash, or ended from the Task Manager). It still holds its memory: end it here.',
    errorTitle: 'Failed to start', showErrors: 'See in logs', lan: 'LAN access', local: 'This computer only',
  },
  est: {
    title: 'VRAM estimate', kv: 'KV cache', experts: 'Experts in VRAM', ram: 'Experts in RAM (computed on CPU)', other: 'Other programs',
    base: 'Resident model (dense layers etc.)', reserve: 'Reserve', spare: 'Buffers & scratch', free: 'Free',
    source: { docs: 'From the docs and one measurement', measured: 'Calibrated by measurement on this machine', rough: 'Rough' },
    startFull: 'At start / context full', actual: 'Actual (engine log)', none: 'Nothing to estimate',
  },
  common: {
    save: 'Save', cancel: 'Cancel', ok: 'OK', delete: 'Delete', copy: 'Copy', copied: 'Copied', refresh: 'Refresh',
    close: 'Close', unset: 'Default', apply: 'Apply', more: 'More', loading: 'Loading…', edit: 'Edit', open: 'Open',
    confirm: 'Confirm', reveal: 'Show', hide: 'Hide',
  },
};

export const t = strings;
