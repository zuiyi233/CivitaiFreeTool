/* 图片归档页：展示扩展 SAVE 徽章保存的原图与生成数据摘要。 */
(() => {
  'use strict';
  const page = document.getElementById('page-images');
  if (!page) return;
  const grid = document.getElementById('iaGrid');
  const empty = document.getElementById('iaEmpty');
  const pathEl = document.getElementById('iaPath');
  const countEl = document.getElementById('iaCount');
  const visibleEl = document.getElementById('iaVisibleCount');
  const statusEl = document.getElementById('iaStatus');
  const searchEl = document.getElementById('iaSearch');
  const refreshBtn = document.getElementById('iaRefresh');
  const openDirBtn = document.getElementById('iaOpenDir');
  const t = (key, params) => (window.CFTI18n ? window.CFTI18n.t(key, params) : key);
  let items = [];
  let info = { configured: true, exists: true, dir: '', total: 0, truncated: false };
  let requestSeq = 0;
  let searchTimer = 0;

  function icon(name) {
    return '<svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><use href="#i-' + name + '"/></svg>';
  }

  function showStatus(text, isError) {
    if (!statusEl) return;
    statusEl.hidden = !text;
    statusEl.textContent = text || '';
    statusEl.classList.toggle('ia-error', !!isError);
  }

  function toast(text) {
    if (typeof showToast === 'function') showToast(text);
    else showStatus(text, true);
  }

  async function call(method, ...args) {
    let result = await api.call(method, ...args);
    if (typeof result === 'string') {
      try { result = JSON.parse(result); } catch (_) { result = {}; }
    }
    return result || {};
  }

  function mediaUrl(item) {
    if (!item) return '';
    return window.__browserMode ? String(item.url_http || '') : String(item.url_local || item.url_http || '');
  }

  function fmtBytes(value) {
    if (typeof fmtSize === 'function') return fmtSize(value);
    const n = Number(value || 0);
    if (!n) return '-';
    const units = ['B', 'KB', 'MB', 'GB', 'TB'];
    let i = 0;
    let size = n;
    while (size >= 1024 && i < units.length - 1) { size /= 1024; i += 1; }
    return (i === 0 ? size : size.toFixed(1)) + ' ' + units[i];
  }

  function fmtDate(ts) {
    if (!ts) return '';
    try {
      return new Intl.DateTimeFormat((window.CFTI18n && window.CFTI18n.locale) || 'zh-CN', {
        year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit',
      }).format(new Date(Number(ts) * 1000));
    } catch (_) {
      return new Date(Number(ts) * 1000).toLocaleString();
    }
  }

  function itemLabel(item) {
    return item.title || item.name || ('#' + (item.id || ''));
  }

  function actionButton(action, iconName, label, item) {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'btn btn-sm ia-action';
    button.dataset.iaAction = action;
    button.dataset.iaPath = item.path;
    button.setAttribute('aria-label', label + ': ' + itemLabel(item));
    button.innerHTML = icon(iconName);
    const caption = document.createElement('span');
    caption.textContent = label;
    button.append(caption);
    return button;
  }

  function missingThumb() {
    const box = document.createElement('span');
    box.className = 'ia-missing';
    box.innerHTML = icon('image');
    return box;
  }

  function renderGrid() {
    grid.textContent = '';
    if (countEl) countEl.textContent = t('images.count', { count: items.length });
    if (visibleEl) {
      visibleEl.textContent = info.truncated
        ? t('images.truncated', { shown: items.length, total: info.total })
        : '';
    }
    if (!items.length) {
      empty.hidden = false;
      grid.hidden = true;
      return;
    }
    grid.hidden = false;
    empty.hidden = true;
    const fragment = document.createDocumentFragment();
    for (const item of items) {
      const card = document.createElement('article');
      card.className = 'ia-card';

      const thumb = document.createElement('button');
      thumb.type = 'button';
      thumb.className = 'ia-thumb';
      thumb.dataset.iaAction = 'open';
      thumb.dataset.iaPath = item.path;
      thumb.setAttribute('aria-label', t('images.open') + ': ' + itemLabel(item));
      if (item.kind === 'video') {
        const video = document.createElement('video');
        video.src = mediaUrl(item);
        video.muted = true;
        video.playsInline = true;
        video.preload = 'none';
        video.tabIndex = -1;
        thumb.append(video);
        const play = document.createElement('span');
        play.className = 'ia-play';
        play.setAttribute('aria-hidden', 'true');
        play.innerHTML = icon('play');
        thumb.append(play);
      } else {
        const img = document.createElement('img');
        img.loading = 'lazy';
        img.decoding = 'async';
        img.alt = itemLabel(item);
        img.src = mediaUrl(item);
        img.addEventListener('error', () => {
          card.classList.add('ia-thumb-missing');
          img.replaceWith(missingThumb());
        }, { once: true });
        thumb.append(img);
      }
      const kind = document.createElement('span');
      kind.className = 'ia-kind';
      kind.textContent = t(item.kind === 'video' ? 'images.kind.video' : 'images.kind.image');
      thumb.append(kind);
      card.append(thumb);

      const body = document.createElement('div');
      body.className = 'ia-body';
      const name = document.createElement('div');
      name.className = 'ia-name';
      name.textContent = item.name || '';
      name.title = item.name || '';
      body.append(name);
      if (item.title && item.title !== item.name) {
        const title = document.createElement('div');
        title.className = 'ia-title';
        title.textContent = item.title;
        title.title = item.title;
        body.append(title);
      }
      const meta = document.createElement('div');
      meta.className = 'ia-meta';
      meta.textContent = [fmtBytes(item.bytes), fmtDate(item.saved_at)].filter(Boolean).join(' · ');
      body.append(meta);
      if (item.base_model || item.model_id) {
        const tags = document.createElement('div');
        tags.className = 'ia-tags';
        for (const text of [item.base_model, item.model_id ? '#' + item.model_id : '']) {
          if (!text) continue;
          const tag = document.createElement('span');
          tag.className = 'ia-tag';
          tag.textContent = text;
          tags.append(tag);
        }
        body.append(tags);
      }
      const prompt = document.createElement('p');
      prompt.className = 'ia-prompt';
      if (item.prompt) {
        prompt.textContent = item.prompt;
      } else {
        prompt.textContent = t('images.noMeta');
        prompt.classList.add('ia-prompt-empty');
      }
      body.append(prompt);
      const actions = document.createElement('div');
      actions.className = 'ia-actions';
      actions.append(
        actionButton('open', 'external', t('images.open'), item),
        actionButton('reveal', 'folder', t('images.reveal'), item),
      );
      body.append(actions);
      card.append(body);
      fragment.append(card);
    }
    grid.append(fragment);
  }

  function renderPath() {
    if (!pathEl) return;
    pathEl.textContent = info.configured
      ? t('images.path', { path: info.dir || '' })
      : t('images.notConfigured');
  }

  async function load(query) {
    const seq = ++requestSeq;
    if (refreshBtn) refreshBtn.disabled = true;
    try {
      const result = await call('archive_images_list', query || '', 500);
      if (seq !== requestSeq) return;
      if (!result.ok) {
        showStatus(t('images.loadFailed') + (result.msg ? ': ' + result.msg : ''), true);
        items = [];
        info = Object.assign({}, info, { exists: false, total: 0, truncated: false });
        renderPath();
        renderGrid();
        return;
      }
      info = {
        configured: result.configured !== false,
        exists: result.exists !== false,
        dir: String(result.dir || ''),
        total: Number(result.total || 0),
        truncated: !!result.truncated,
      };
      items = Array.isArray(result.items) ? result.items : [];
      showStatus('', false);
      renderPath();
      renderGrid();
    } catch (_) {
      if (seq !== requestSeq) return;
      showStatus(t('images.loadFailed'), true);
      items = [];
      info = Object.assign({}, info, { exists: false, total: 0, truncated: false });
      renderPath();
      renderGrid();
    } finally {
      if (seq === requestSeq && refreshBtn) refreshBtn.disabled = false;
    }
  }

  function onGridClick(ev) {
    const button = ev.target.closest('[data-ia-action]');
    if (!button) return;
    const path = button.dataset.iaPath || '';
    if (!path) return;
    if (button.dataset.iaAction === 'open') {
      Promise.resolve(api.call('open_url', path))
        .then((ok) => { if (ok === false) toast(t('images.openFailed')); })
        .catch(() => toast(t('images.openFailed')));
    } else if (button.dataset.iaAction === 'reveal') {
      Promise.resolve(api.call('open_in_folder', path))
        .then((result) => { if (result && result.ok === false) toast(t('images.openFailed')); })
        .catch(() => toast(t('images.openFailed')));
    }
  }

  grid.addEventListener('click', onGridClick);
  if (refreshBtn) refreshBtn.addEventListener('click', () => load(searchEl ? searchEl.value.trim() : ''));
  if (openDirBtn) {
    openDirBtn.addEventListener('click', async () => {
      openDirBtn.disabled = true;
      try {
        const result = await call('archive_images_open_dir');
        if (!result.ok) toast(t('images.openDirFailed'));
        else load(searchEl ? searchEl.value.trim() : '');
      } catch (_) {
        toast(t('images.openDirFailed'));
      } finally {
        openDirBtn.disabled = false;
      }
    });
  }
  if (searchEl) {
    searchEl.addEventListener('input', () => {
      clearTimeout(searchTimer);
      searchTimer = setTimeout(() => load(searchEl.value.trim()), 200);
    });
  }
  window.addEventListener('cft:page-changed', (ev) => {
    if (ev && ev.detail && ev.detail.page === 'images') load(searchEl ? searchEl.value.trim() : '');
  });
  window.addEventListener('cft:language-changed', () => {
    renderPath();
    renderGrid();
  });
  if (page.classList.contains('active')) load('');
  window.CftImageArchive = { reload: () => load(searchEl ? searchEl.value.trim() : '') };
})();