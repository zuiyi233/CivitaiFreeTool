// 下载证据：把桌面端 job_ledger + asset_state 的单条结果渲染到扩展任务行内。
// 通过 popup 传入的 rpc 调用，不缓存、不写 storage；桥不可用或旧桌面端时如实显示原因。
(function () {
  const JOB = {
    pending: '排队中', queued: '排队中', downloading: '下载中', retrying: '等待重试',
    paused: '已暂停', done: '已完成', error: '失败', canceled: '已取消', canceled_by_user: '已取消',
    interrupted: '已中断',
  };
  const ASSET = {
    verified: '已校验', present_unverified: '文件存在（未校验）', archived: '已归档',
    downloading: '下载中', queued: '排队中', failed: '失败', missing: '文件缺失',
    skipped_paid: '已跳过（付费）', unknown: '未知',
  };
  const VERIFY = { verified: '已校验', mismatch: '校验不一致', unverified: '未校验' };
  const EVENT = {
    created: '创建任务', download_queued: '重新排队', download_running: '开始/继续下载',
    download_waiting_retry: '等待重试', download_paused: '暂停', download_done: '完成并校验',
    download_failed: '下载失败', download_cancelled: '取消', download_interrupted: '中断',
    import_queued: '导入排队', import_running: '导入中', import_done: '导入完成',
    import_failed: '导入失败', history_import: '补录历史', progress: '进度',
  };
  const CLOCK = (value) => {
    const n = Number(value);
    if (!Number.isFinite(n) || n <= 0) return '-';
    try { return new Date(n > 1e12 ? n : n * 1000).toLocaleTimeString(); } catch (_) { return '-'; }
  };
  const label = (map, value, fallback) => map[value] || fallback || String(value || '-');
  const shortSha = (value) => {
    const text = String(value || '');
    return text.length > 20 ? text.slice(0, 16) + '…' : text || '-';
  };
  function diagnose(data) {
    const job = (data && data.job) || {};
    const result = job.result || {};
    const asset = (data && data.asset) || {};
    const text = [job.error, result.error, job.message, result.message].filter(Boolean).join(' ');
    const lower = text.toLowerCase();
    if (asset.status === 'missing') {
      return '文件缺失：在 CFT 重新下载或检查文件是否被移动；不要直接删除 .part 或任务记录。';
    }
    if (result.verification === 'mismatch' || /sha256|hash mismatch|校验不一致|corrupt/.test(lower)) {
      return '校验不一致：先备份原文件，再在 CFT 重新校验或重新下载，不要直接使用。';
    }
    if (/429|rate limit|too many|限流/.test(lower)) {
      return '被限流：稍后重试并降低并发；不要把 429 当成文件缺失。';
    }
    if (/401|403|unauthorized|forbidden|api key|token/.test(lower)) {
      return '鉴权失败：检查 CFT 中保存的 Civitai API Key/登录状态和账号权限。';
    }
    if (/enospc|no space|disk full|空间不足|磁盘满/.test(lower)) {
      return '磁盘空间不足：清理空间或更换下载目录后重试；不要清理任务账本。';
    }
    if (/eacces|eperm|permission denied|权限/.test(lower)) {
      return '权限拒绝：检查下载目录与 CFT 进程权限，或换一个可写目录重试。';
    }
    if (/timeout|timed out|econn|connection reset|network|proxy|ssl|cert|断流|连接/.test(lower)) {
      return '网络/代理异常：检查代理和网络后重试；已下载的 .part 可继续，不要先删。';
    }
    if (/404|not found|不存在|已删除/.test(lower)) {
      return '源文件不存在或链接失效：回到 Civitai 页面确认版本；不要反复重试。';
    }
    if (job.status === 'error' || text) {
      return '下载失败：在 CFT 失败诊断/日志中查看具体原因；可先重试或更换线路。';
    }
    return '';
  }

  const row = (labelText, value, className) => {
    const div = document.createElement('div');
    div.className = 'te-row' + (className ? ' ' + className : '');
    const key = document.createElement('span'); key.textContent = labelText;
    const val = document.createElement('b'); val.textContent = value || '-'; val.title = value || '';
    div.append(key, val);
    return div;
  };

  function render(data) {
    const box = document.createElement('div');
    box.className = 'task-evidence';
    const head = document.createElement('div');
    head.className = 'te-head';
    const title = document.createElement('strong'); title.textContent = '下载证据';
    const close = document.createElement('button');
    close.className = 'te-close'; close.type = 'button'; close.textContent = '收起';
    head.append(title, close);
    box.append(head);
    const job = (data && data.job) || {};
    const payload = job.payload || {};
    const result = job.result || {};
    const asset = (data && data.asset) || {};
    const path = result.path || [payload.dest_dir, payload.filename].filter(Boolean).join('\\');
    box.append(
      row('作业', label(JOB, job.status)), 
      row('尝试', String(job.attempts || 0)),
      row('更新', CLOCK(job.updated_at || job.finished_at)),
      row('文件', payload.filename || job.label || '-'),
      row('路径', path || '-'),
      row('SHA256', shortSha(result.sha256), 'te-mono'),
      row('校验', label(VERIFY, result.verification || 'unverified')),
      row('资产', label(ASSET, asset.status))
    );
    if (job.error) box.append(row('错误', job.error, 'te-error'));
    const advice = diagnose(data);
    if (advice) box.append(row('建议', advice, 'te-advice'));
    const events = Array.isArray(data && data.events) ? data.events.slice(-6) : [];
    const list = document.createElement('div');
    list.className = 'te-events';
    if (!events.length) {
      const empty = document.createElement('p'); empty.className = 'te-empty'; empty.textContent = '暂无账本记录';
      list.append(empty);
    } else {
      for (const event of events) {
        const item = document.createElement('div'); item.className = 'te-event';
        const time = document.createElement('time'); time.textContent = CLOCK(event.at);
        const body = document.createElement('span');
        const move = event.from_status && event.to_status && event.from_status !== event.to_status
          ? ' · ' + label(JOB, event.from_status) + ' → ' + label(JOB, event.to_status) : '';
        body.textContent = label(EVENT, event.event, event.event) + move;
        item.append(time, body);
        if (event.data && (event.data.error || event.data.message)) {
          const detail = document.createElement('small'); detail.textContent = event.data.error || event.data.message;
          item.append(detail);
        }
        list.append(item);
      }
    }
    box.append(list);
    return box;
  }

  async function toggle(button, taskId, rpc, container) {
    if (!button || !taskId || !container || typeof rpc !== 'function') return;
    const current = container.querySelector('.task-evidence');
    if (current) {
      current.remove();
      button.textContent = '证据';
      return;
    }
    button.disabled = true;
    button.textContent = '读取中…';
    let result;
    try {
      result = await rpc('download_evidence', [taskId, 120], 12000);
    } catch (error) {
      result = { ok: false, error: String((error && error.message) || error) };
    }
    button.disabled = false;
    const failed = !result || !result.ok || !result.result || result.result.ok === false;
    let box;
    if (failed) {
      box = document.createElement('div');
      box.className = 'task-evidence te-error';
      box.textContent = '证据读取失败：' + String((result && (result.error || (result.result && result.result.msg))) || '需要 CFT 2.13.6+') +
        '；下载状态仍以 CFT 为准。';
    } else {
      box = render(result.result);
    }
    button.textContent = '收起证据';
    const close = box.querySelector('.te-close');
    if (close) close.addEventListener('click', () => {
      box.remove();
      button.textContent = '证据';
    });
    container.append(box);
  }

  globalThis.CftEvidence = { render, toggle, diagnose, labels: { job: JOB, asset: ASSET, event: EVENT } };
})();
