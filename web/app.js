'use strict';

const page = document.querySelector('#page');
const dialog = document.querySelector('#dialog');
const wizardDialog = document.querySelector('#wizard-dialog');
const toast = document.querySelector('#toast');
let prefs = {profile_name: 'Empath', theme: 'dark', lang: 'ru', onboarding_done: false};
const t = (key, vars) => {
  const dict = (window.KADR_I18N && window.KADR_I18N[prefs.lang]) || (window.KADR_I18N && window.KADR_I18N.ru) || {};
  let s = dict[key] ?? (window.KADR_I18N?.ru?.[key] ?? key);
  if (vars) for (const [k, v] of Object.entries(vars)) s = s.replaceAll('{' + k + '}', String(v));
  return s;
};
const sectionTitle = key => ({
  overview: t('navOverview'),
  drafts: t('navDrafts'),
  calendar: t('navCalendar'),
  stats: t('navStats'),
  analytics: t('navYt'),
  vk: t('navVk'),
  tiktok: t('navTt'),
  ideas: t('navIdeas'),
  settings: t('navSettings'),
}[key] || t('navOverview'));
const applyPreferences = () => {
  document.documentElement.dataset.theme = prefs.theme === 'light' ? 'light' : 'dark';
  document.documentElement.lang = prefs.lang === 'en' ? 'en' : 'ru';
  document.title = t('pageTitle');
  const tc = document.querySelector('meta[name="theme-color"]');
  if (tc) tc.content = prefs.theme === 'light' ? '#f4f5f8' : '#141519';
  const ch = document.querySelector('#channel-name');
  if (ch) ch.textContent = prefs.profile_name || 'Empath';
  const ico = document.querySelector('#workspace-icon');
  if (ico) ico.textContent = ((prefs.profile_name || 'E').trim()[0] || 'E').toUpperCase();
  const brand = document.querySelector('#brand-name');
  if (brand) brand.textContent = t('brand');
  document.querySelectorAll('[data-i18n]').forEach(el => {
    const key = el.getAttribute('data-i18n');
    if (key) el.textContent = t(key);
  });
  const top = document.querySelector('#topbar-section');
  if (top) top.textContent = sectionTitle(active);
};
async function loadPreferences() {
  try {
    const loaded = await request('/api/preferences');
    prefs = {...prefs, ...loaded};
  } catch {
    // Keep defaults if preferences endpoint is unavailable.
  }
  applyPreferences();
}
async function savePreferences(patch) {
  const saved = await request('/api/preferences', 'POST', patch);
  prefs = {...prefs, ...saved};
  applyPreferences();
  return prefs;
}
let wizardStep = 0;
let wizardBusy = false;
let onbBannerDismissed = false;
let draftCoverFrames = null;
let draftCoverFramesFor = null;
const WIZ_STEPS = ['youtube_ru', 'vk', 'youtube_en', 'tiktok', 'done'];
const number = new Intl.NumberFormat('ru-RU', {maximumFractionDigits: 2});
const dateTime = new Intl.DateTimeFormat('ru-RU', {
  dateStyle: 'medium', timeStyle: 'short', timeZone: 'Europe/Moscow'
});
const allowed = new Set(['overview', 'ideas', 'drafts', 'calendar', 'stats', 'analytics', 'vk', 'tiktok', 'settings']);
const sectionTitles = {
  overview: 'Обзор',
  drafts: 'Публикации',
  calendar: 'Календарь',
  stats: 'Аналитика',
  analytics: 'YouTube',
  vk: 'VK Видео',
  tiktok: 'TikTok',
  ideas: 'Поиск тем',
  settings: 'Настройки',
};
const PLATFORMS = {
  youtube_ru: {key: 'youtube_ru', label: 'YouTube RU', short: 'RU', icon: '▶', desc: 'Основной канал Shorts и Long', route: '#analytics'},
  youtube_en: {key: 'youtube_en', label: 'YouTube EN', short: 'EN', icon: '▶', desc: 'Англоязычный канал', route: '#analytics'},
  vk:         {key: 'vk',         label: 'VK Видео',   short: 'VK', icon: 'VK', desc: 'Клипы и видео в сообщество', route: '#vk'},
  tiktok:     {key: 'tiktok',     label: 'TikTok',     short: 'TT', icon: '♪', desc: 'Публикация по API и аналитика', route: '#tiktok'},
};
const TARGET_ORDER = ['youtube_ru', 'youtube_en', 'vk', 'tiktok'];
const dest = {public: 'Открытый доступ', unlisted: 'Доступ по ссылке', private: 'Приватный доступ'};
const columns = {
  day: 'Дата (PT)', views: 'Просмотры', engagedViews: 'Вовлеч. просмотры',
  estimatedMinutesWatched: 'Минуты просмотра', subscribersGained: 'Подписки',
  averageViewDuration: 'Средняя длительность, с', averageViewPercentage: 'Средний просмотр, %',
  elapsedVideoTimeRatio: 'Позиция в видео, %', audienceWatchRatio: 'Доля просмотров, %',
  relativeRetentionPerformance: 'Относительное удержание'
};
const TT_PRIVACY_LABELS = {
  PUBLIC_TO_EVERYONE: 'Публично (Public to everyone)',
  MUTUAL_FOLLOW_FRIENDS: 'Друзья (Mutual followers)',
  FOLLOWER_OF_CREATOR: 'Подписчики (Followers only)',
  SELF_ONLY: 'Только я (Private / Only me)',
};

const escapeHTML = value => String(value ?? '').replace(/[&<>"']/g, char => (
  {'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[char]
));
const shortLink = id => /^[A-Za-z0-9_-]{11}$/.test(id) ? 'https://youtu.be/' + id : '';
const safeRemoteUrl = url => /^https:\/\/(?:www\.tiktok\.com|vk\.ru|vk\.com|youtu\.be|www\.youtube\.com)\//.test(url || '') ? url : '';
const ttLink = url => /^https:\/\/www\.tiktok\.com\//.test(url || '') ? url : '';
const thumbURL = url => /^https:\/\/(?:[a-z0-9-]+\.)?ytimg\.com\//.test(url || '') ? url : '';
const fmt = value => value == null ? '—' : number.format(value);
const stamp = value => value ? dateTime.format(new Date(value)) : '—';
const button = (text, action, attrs = '', cls = '') =>
  '<button type="button" class="button small ' + cls + '" data-action="' + action + '" ' + attrs + '>' + text + '</button>';
const notice = text => '<p class="empty">' + escapeHTML(text) + '</p>';
const pMeta = target => PLATFORMS[target] || PLATFORMS.youtube_ru;
const pBadge = target => {
  const p = pMeta(target);
  return '<span class="p-badge ' + p.key + '">' + p.short + '</span>';
};

let data = {google: {}, tiktok: {}, jobs: []};
let platforms = null;
let vkMeta = {connected: false, account: null, auto_refresh: false};
let active = 'overview';
let editing = null;
let draftTarget = 'youtube_ru';
let draftTargets = new Set(['youtube_ru']);
let draftScheduleMode = 'stagger';
let draftStaggerMinutes = 15;
let draftCopyCover = true;
let draftOverrides = {};
let draftCrosspostResult = null;
let calView = 'week';
let calOffset = 0;
let calFilterPlatform = 'all';
let calPrefillSchedule = null;
let statsDays = 30;
let statsPlatform = 'all';
let statsData = null;
const CAL_SLOTS = ['12:00', '16:00', '20:00'];
const CAL_WEEKDAYS = ['Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб', 'Вс'];
const calMonthFmt = new Intl.DateTimeFormat('ru-RU', {month: 'long', year: 'numeric', timeZone: 'UTC'});
const calShortFmt = new Intl.DateTimeFormat('ru-RU', {day: 'numeric', month: 'short', timeZone: 'UTC'});
let draftFilterPlatform = 'all';
let draftFilterState = 'all';
let draftSearch = '';
let draftPreflight = null;
let ttCreatorInfo = null;
let ttPreferredJobId = null;
let trendRows = new Map();
let activePoll = false;
let toastTimer;

async function request(path, method = 'GET', body) {
  const headers = {'X-Kadr': 'local'};
  if (body && !(body instanceof File)) {
    headers['Content-Type'] = 'application/json';
    body = JSON.stringify(body);
  }
  const response = await fetch(path, {method, headers, body});
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || 'Запрос не выполнен.');
  return result;
}

function alertUser(message, error = false) {
  clearTimeout(toastTimer);
  toast.textContent = message;
  toast.hidden = false;
  toast.classList.toggle('error', error);
  toastTimer = setTimeout(() => { toast.hidden = true; }, error ? 9000 : 4200);
}

function updateTopbarStatus() {
  const box = document.querySelector('#topbar-status');
  if (!box) return;
  if (!platforms) {
    const on = Boolean(data.google.hasAccess);
    box.innerHTML = '<a class="connection ' + (on ? 'online' : '') + '" href="#settings"><i></i>' +
      (on ? 'YouTube подключён' : 'Локальный режим') + '</a>';
    return;
  }
  box.innerHTML = TARGET_ORDER.map(key => {
    const p = PLATFORMS[key];
    const ok = Boolean(platforms[key]?.ready);
    return '<a class="conn-pill ' + (ok ? 'ok' : '') + '" href="' + (ok ? p.route : '#settings') +
      '" title="' + escapeHTML(p.label + ': ' + (platforms[key]?.detail || (ok ? 'Подключён' : 'Не подключён'))) + '"><i></i>' + p.short + '</a>';
  }).join('');
}

async function reload() {
  data = await request('/api/overview');
  updateTopbarStatus();
}

async function refreshPlatforms() {
  try {
    const [p, v] = await Promise.all([
      request('/api/platforms'),
      request('/api/platforms/vk'),
    ]);
    platforms = p;
    vkMeta = v;
    updateTopbarStatus();
    if (active === 'overview' || active === 'vk' || active === 'settings' || active === 'analytics') {
      renderPlatformDependentParts();
    }
  } catch {
    // Keep UI responsive even if an external API is temporarily offline.
  }
}

function renderPlatformDependentParts() {
  const grid = document.querySelector('#overview-platforms');
  if (grid) grid.innerHTML = platformCardsHTML();
  const onb = document.querySelector('#onboarding-banner-slot');
  if (onb) onb.innerHTML = onboardingBannerHTML();
  const vkStatus = document.querySelector('#vk-hero-slot');
  if (vkStatus) vkStatus.innerHTML = vkHeroHTML();
  const setGrid = document.querySelector('#settings-grid');
  if (setGrid && !setGrid.dataset.dirty) setGrid.innerHTML = settingsCardsHTML();
  const ytStrip = document.querySelector('#yt-channels-strip');
  if (ytStrip) ytStrip.innerHTML = ytChannelsStripHTML();
  if (wizardDialog && wizardDialog.open) renderWizard();
}

function intro(title, subtitle, action = '') {
  return '<div class="intro"><div><h1>' + title + '</h1><p>' + subtitle + '</p></div>' + action + '</div>';
}

function state(job) {
  if (job.state === 'draft') return [t('stDraft'), ''];
  if (job.state === 'sending') return [t('stUploading') + ' ' + (job.progress || 0) + '%', 'warn'];
  if (job.state === 'retryable') return [t('stRetry'), 'bad'];
  if (job.state === 'review') return [t('stReview'), 'warn'];
  if (job.remote_state === 'failed' || job.remote_state === 'rejected') return [t('stRejected'), 'bad'];
  const target = job.target || 'youtube_ru';
  if (target === 'vk' && job.state === 'uploaded') {
    return job.remote_state === 'postponed' ? [t('stScheduled'), 'info'] : [t('stVkDone'), 'good'];
  }
  if (target === 'tiktok' && job.state === 'uploaded') {
    return [job.remote_state === 'inbox' ? t('stTtInbox') : t('stTtDone'), 'good'];
  }
  if (job.remote_privacy === 'public' && job.remote_state === 'processed') return [t('stPublished'), 'good'];
  if (job.schedule && job.remote_privacy === 'private' && Date.parse(job.schedule) > Date.now()) {
    return [t('stScheduled'), 'info'];
  }
  if (job.remote_state && job.remote_state !== 'processed') return [t('stProcessing'), 'warn'];
  return [dest[job.remote_privacy] || t('stUploaded'), 'good'];
}

function jobURL(job) {
  if (job.youtube_id) return shortLink(job.youtube_id);
  return safeRemoteUrl(job.remote_url);
}

function jobsHTML(jobs, context = 'overview') {
  if (!jobs.length) {
    return '<div class="empty-box"><strong>' + escapeHTML(t('emptyTitle')) + '</strong>' +
      escapeHTML(context === 'drafts' ? t('emptyDrafts') : t('emptyOverview')) + '</div>';
  }
  return jobs.map(job => {
    const [label, tone] = state(job);
    const target = job.target || 'youtube_ru';
    const title = escapeHTML(job.title);
    const url = jobURL(job);
    const titleHTML = url ? '<a target="_blank" rel="noopener" href="' + escapeHTML(url) + '">' + title + ' ↗</a>' : title;
    const thumb = job.cover
      ? '<img class="job-thumb" src="/api/drafts/' + encodeURIComponent(job.id) + '/cover" alt="">'
      : '<div class="job-thumb" aria-hidden="true">' + pMeta(target).icon + '</div>';
    const when = job.published ? stamp(job.published) + ' ' + t('tzMsk') :
      job.schedule ? t('planPrefix') + stamp(job.schedule) + ' ' + t('tzMsk') : t('noSchedule');
    const siblingCount = job.crosspost_group
      ? data.jobs.filter(row => row.crosspost_group === job.crosspost_group).length
      : 0;
    const ttFullLen = target === 'tiktok'
      ? (job.description ? `${job.title || ''}\n\n${job.description}` : (job.title || '')).trim().length
      : 0;
    const qcChip = job.qc_status
      ? '<span class="chip qc-chip ' + escapeHTML(String(job.qc_status).toLowerCase()) + '">' +
        escapeHTML(t('qcLabel') + ' ' + job.qc_status) + '</span>'
      : '';
    const mediaChips =
      '<span class="chip ' + (job.video ? 'ok' : '') + '">' + escapeHTML(job.video ? 'MP4 ✓' : t('noMp4')) + '</span>' +
      (job.cover ? '<span class="chip ok">' + escapeHTML(t('coverOk')) + '</span>' : '') +
      qcChip +
      (siblingCount > 1 ? '<span class="chip cp">↔ ' + siblingCount + escapeHTML(t('platformsShort')) + '</span>' : '') +
      (target === 'tiktok' && ttFullLen > 2200 ? '<span class="chip warn">' + escapeHTML(t('captionShort') + ttFullLen + '/2200') + '</span>' : '') +
      (job.auto && job.state === 'draft' ? '<span class="chip ok">' + escapeHTML(t('autopilotChip')) + '</span>' : '');
    const err = job.message ? '<div class="job-error">' + escapeHTML(job.message) + '</div>' : '';

    let right = '<span class="status ' + tone + '">' + escapeHTML(label) + '</span>';
    if (context === 'drafts' || context === 'vk') {
      const btns = [];
      if (job.state === 'draft') {
        btns.push(button(escapeHTML(t('editBtn')), 'edit', 'data-id="' + job.id + '"'));
      }
      if (job.video && job.state === 'draft' && context === 'drafts') {
        btns.push(button(escapeHTML(t('crosspostBtn')), 'open-crosspost', 'data-id="' + job.id + '"'));
      }
      if (job.video && (job.state === 'draft' || job.state === 'retryable')) {
        if (target === 'tiktok') {
          btns.push(button(escapeHTML(t('openTtBtn')), 'open-tt', 'data-id="' + job.id + '"', 'primary'));
        } else {
          const btnCls = target === 'vk' ? 'vk-btn' : 'primary';
          btns.push(button(escapeHTML(job.state === 'draft' ? t('publishBtn') : t('retryBtn')), 'upload', 'data-id="' + job.id + '"', btnCls));
        }
      }
      if (job.state === 'draft') {
        const delLbl = escapeHTML(t('deleteDraftTitle'));
        btns.push(button('✕', 'delete-draft', 'data-id="' + job.id + '" title="' + delLbl + '" aria-label="' + delLbl + '"', 'danger'));
      }
      right += '<div class="actions">' + btns.join('') + '</div>';
    } else if (job.latest?.views != null) {
      right += '<b>' + fmt(job.latest.views) + ' <small class="muted">' + escapeHTML(t('viewsShort')) + '</small></b>';
    }

    return '<div class="job-row">' + thumb +
      '<div><div class="job-title-line">' + pBadge(target) + '<h3>' + titleHTML + '</h3></div>' +
      '<div class="job-meta"><span>' + escapeHTML(when) + '</span>' + mediaChips + '</div>' + err +
      '</div><div class="right">' + right + '</div></div>';
  }).join('');
}

function platformCardsHTML() {
  return TARGET_ORDER.map(key => {
    const p = PLATFORMS[key];
    const st = platforms?.[key];
    const ready = Boolean(st?.ready);
    const total = data.jobs.filter(j => (j.target || 'youtube_ru') === key).length;
    const draftsCount = data.jobs.filter(j => (j.target || 'youtube_ru') === key && j.state === 'draft').length;
    const badge = platforms
      ? '<span class="status ' + (ready ? 'good' : 'warn') + '">' + escapeHTML(ready ? t('connected') : t('needsSetup')) + '</span>'
      : '<span class="status">' + escapeHTML(t('checking')) + '</span>';
    const detail = st?.detail || p.desc;
    const actionLink = ready
      ? '<a class="text-link" href="' + p.route + '">' + escapeHTML(t('openArrow')) + '</a>'
      : '<a class="text-link" href="#settings">' + escapeHTML(t('connectArrow')) + '</a>';
    return '<div class="plat-card">' +
      '<div class="plat-card-head"><div class="plat-card-title"><span class="p-icon ' + key + '">' + p.icon + '</span>' +
      '<strong>' + p.label + '</strong></div>' + badge + '</div>' +
      '<div class="plat-card-meta">' + escapeHTML(detail) + '</div>' +
      '<div class="plat-card-foot"><span>' + escapeHTML(t('videosCount')) + ': ' + total + (draftsCount ? ' · ' + escapeHTML(t('draftsShort')) + ' ' + draftsCount : '') + '</span>' + actionLink + '</div>' +
      '</div>';
  }).join('');
}

function onboardingBannerHTML() {
  if (!platforms || prefs.onboarding_done || onbBannerDismissed) return '';
  const done = TARGET_ORDER.filter(k => platforms[k]?.ready).length;
  if (done >= TARGET_ORDER.length) return '';
  return '<div class="onboarding-banner"><div><strong>' + escapeHTML(t('onbBannerTitle')) + '</strong>' +
    '<small>' + escapeHTML(t('onbBannerDesc', {done})) + '</small></div>' +
    '<div class="actions">' +
      button(escapeHTML(t('onbBannerBtn')), 'open-wizard', '', 'primary') +
      button(escapeHTML(t('onbDismiss')), 'dismiss-onb', '', 'secondary') +
    '</div></div>';
}

function overview() {
  const jobs = data.jobs;
  const published = jobs.filter(j => ['Опубликован', 'Загружен в VK', 'Отправлен в TikTok'].includes(state(j)[0]));
  const queued = jobs.filter(j => ['draft', 'sending'].includes(j.state) || state(j)[0] === 'Запланирован');
  const attention = jobs.filter(j => ['retryable', 'review'].includes(j.state) || (j.state === 'draft' && !j.video));
  const recent = [...jobs].sort((a, b) => String(b.published || b.updated).localeCompare(String(a.published || a.updated)));

  return intro(
    escapeHTML(t('navOverview')),
    escapeHTML(t('overviewSub')),
    '<button class="button primary" data-action="new">' + escapeHTML(t('newVideoBtn')) + '</button>'
  ) +
  '<div id="onboarding-banner-slot">' + onboardingBannerHTML() + '</div>' +
  '<div class="grid-4" id="overview-platforms">' + platformCardsHTML() + '</div>' +
  '<div class="grid section-gap">' +
    '<div class="panel metric accent"><span>' + escapeHTML(t('kpiPublished')) + '</span><b>' + fmt(published.length) + '</b><small>' + escapeHTML(t('kpiPublishedSub')) + '</small></div>' +
    '<div class="panel metric"><span>' + escapeHTML(t('kpiQueued')) + '</span><b>' + fmt(queued.length) + '</b><small>' + escapeHTML(t('kpiQueuedSub')) + '</small></div>' +
    '<div class="panel metric ' + (attention.length ? 'warn-card' : '') + '"><span>' + escapeHTML(t('kpiAttention')) + '</span><b>' + fmt(attention.length) + '</b><small>' +
      escapeHTML(attention.length ? t('kpiAttentionSub') : t('kpiAttentionOk')) + '</small></div>' +
  '</div>' +
  '<section class="panel section-gap"><div class="panel-head"><h2>' + escapeHTML(t('recentPubs')) + '</h2>' +
    '<div class="actions"><a class="text-link" href="#drafts">' + escapeHTML(t('allPubsArrow')) + '</a></div></div>' +
    jobsHTML(recent.slice(0, 8), 'overview') + '</section>';
}

function moscowInput(value) {
  if (!value) return '';
  return new Date(Date.parse(value) + 10800000).toISOString().slice(0, 16);
}

function filteredDrafts() {
  const q = draftSearch.trim().toLowerCase();
  return data.jobs.filter(job => {
    const target = job.target || 'youtube_ru';
    if (draftFilterPlatform !== 'all' && target !== draftFilterPlatform) return false;
    const stLabel = state(job)[0];
    if (draftFilterState === 'draft' && job.state !== 'draft') return false;
    if (draftFilterState === 'active' && !['sending', 'retryable', 'review'].includes(job.state) && stLabel !== 'Запланирован') return false;
    if (draftFilterState === 'done' && !['Опубликован', 'Загружен в VK', 'Отправлен в TikTok', 'В черновиках TikTok'].includes(stLabel)) return false;
    if (q && !(job.title || '').toLowerCase().includes(q) && !(job.description || '').toLowerCase().includes(q)) return false;
    return true;
  });
}

function draftsTargetHint(target) {
  if (target === 'vk') return t('hintVk');
  if (target === 'tiktok') return t('hintTt');
  if (target === 'youtube_en') return t('hintEn');
  return t('hintRu');
}

function qcCardHTML(qc) {
  if (!qc) {
    return '<div class="qc-empty">' + escapeHTML(t('qcMissing')) + '</div>';
  }
  const st = String(qc.status || 'WARN').toUpperCase();
  const cls = st === 'PASS' ? 'pass' : (st === 'FAIL' ? 'fail' : 'warn');
  const srcLabel = qc.source === 'sidecar' ? t('qcSourceSidecar') : t('qcSourceDb');
  const metrics = [];
  if (qc.LUFS != null) metrics.push('<span class="qc-metric">LUFS <b>' + escapeHTML(String(qc.LUFS)) + '</b></span>');
  if (qc.true_peak != null) metrics.push('<span class="qc-metric">TP <b>' + escapeHTML(String(qc.true_peak)) + ' dB</b></span>');
  if (qc.av_delta_sec != null) metrics.push('<span class="qc-metric">A/V Δ <b>' + escapeHTML(String(qc.av_delta_sec)) + ' s</b></span>');
  if (qc.whisper_similarity != null) metrics.push('<span class="qc-metric">Whisper <b>' + escapeHTML((Number(qc.whisper_similarity) * 100).toFixed(1)) + '%</b></span>');
  const issues = [
    ...(qc.failures || []).map(x => '<div class="qc-issue fail">✕ ' + escapeHTML(x) + '</div>'),
    ...(qc.warnings || []).map(x => '<div class="qc-issue warn">! ' + escapeHTML(x) + '</div>'),
  ];
  const hint = qc.fix_hint
    ? '<div class="qc-fix-hint"><strong>' + escapeHTML(t('qcFixHint')) + '</strong> ' + escapeHTML(qc.fix_hint) + '</div>'
    : '';
  return '<div class="qc-card ' + cls + '">' +
    '<div class="qc-head"><strong>' + escapeHTML(t('qcTitle')) + '</strong>' +
    '<div class="qc-head-right"><span class="qc-source">' + escapeHTML(srcLabel) + '</span>' +
    '<span class="qc-badge ' + cls + '">' + escapeHTML(st) + '</span></div></div>' +
    (metrics.length ? '<div class="qc-metrics">' + metrics.join('') + '</div>' : '') +
    (issues.length ? '<div class="qc-issues">' + issues.join('') + '</div>' : '') +
    hint +
  '</div>';
}

function preflightHTML() {
  if (!draftPreflight) return '';
  const hasQc = Boolean(draftPreflight.qc);
  const items = [];
  for (const e of draftPreflight.errors || []) {
    if (hasQc && String(e).startsWith('qc_fail:')) continue;
    items.push('<div class="pf-item error">✕ ' + escapeHTML(e) + '</div>');
  }
  for (const w of draftPreflight.warnings || []) {
    if (hasQc && String(w).startsWith('qc_warn:')) continue;
    items.push('<div class="pf-item warn">! ' + escapeHTML(w) + '</div>');
  }
  if (!items.length && (!hasQc || draftPreflight.qc.status === 'PASS')) {
    items.push('<div class="pf-item ok">' + escapeHTML(t('preflightOk')) + '</div>');
  }
  return '<div class="preflight-list">' + qcCardHTML(draftPreflight.qc) + items.join('') + '</div>';
}

function selectedTargetsOrdered() {
  const ordered = TARGET_ORDER.filter(k => draftTargets.has(k));
  return ordered.length ? ordered : [draftTarget || 'youtube_ru'];
}

function calcStaggeredMoscow(baseInput, index, mode, stepMinutes) {
  if (!baseInput) return 'без расписания';
  const baseMs = Date.parse(baseInput + ':00+03:00');
  if (!Number.isFinite(baseMs)) return 'без расписания';
  const offset = mode === 'same' ? 0 : index * stepMinutes;
  return dateTime.format(new Date(baseMs + offset * 60000)) + ' МСК' + (offset ? ' (+' + offset + ' м)' : '');
}

function crosspostPreviewHTML(titleVal = '', descVal = '', schedInput = '') {
  const selected = selectedTargetsOrdered();
  if (selected.length < 2) return '';
  return selected.map((key, idx) => {
    const ov = draftOverrides[key] || {};
    const tText = (ov.title != null && ov.title !== '' ? ov.title : titleVal).trim();
    const dText = (ov.description != null && ov.description !== '' ? ov.description : descVal).trim();
    const sInput = ov.schedule || '';
    const when = sInput
      ? calcStaggeredMoscow(sInput, 0, 'same', 0)
      : calcStaggeredMoscow(schedInput, idx, draftScheduleMode, draftStaggerMinutes);
    const warns = [];
    if ((key === 'youtube_ru' || key === 'youtube_en') && tText.length > 70) {
      warns.push('Заголовок ' + tText.length + '/100 (>70 обрежется на мобильных)');
    }
    if (key === 'tiktok') {
      const capLen = (dText ? tText + '\n\n' + dText : tText).length;
      if (capLen > 2200) {
        warns.push('Подпись TikTok ' + capLen + '/2200 — черновик создастся с предупреждением!');
      } else {
        warns.push('TikTok: auto=0, подтверждение вручную во вкладке «TikTok»');
      }
    }
    return '<div class="cp-preview-row">' +
      '<div class="cp-preview-left">' + pBadge(key) + '<strong>' + escapeHTML(pMeta(key).label) + '</strong>' +
      (idx === 0 ? '<span class="chip">основной</span>' : '') + '</div>' +
      '<div class="cp-preview-left"><span class="cp-preview-meta">' + escapeHTML(when) + '</span>' +
      (warns.length ? '<span class="cp-preview-warn">· ' + escapeHTML(warns.join(' · ')) + '</span>' : '') +
      '</div></div>';
  }).join('');
}

function crosspostOverridesHTML() {
  const selected = selectedTargetsOrdered();
  if (selected.length < 2) return '';
  return '<details class="cp-overrides"><summary>Свои заголовки, описания и время по площадкам (опционально)</summary>' +
    '<div class="cp-overrides-body">' +
    selected.slice(1).map(key => {
      const ov = draftOverrides[key] || {};
      return '<div class="cp-override-card">' +
        '<div class="cp-override-title">' + pBadge(key) + escapeHTML(pMeta(key).label) + '</div>' +
        '<div class="two">' +
          '<label class="field">Свой заголовок<input data-cp-override="' + key + '" data-cp-field="title" maxlength="100" placeholder="По умолчанию как основной" value="' + escapeHTML(ov.title || '') + '"></label>' +
          '<label class="field">Своё время · МСК<input type="datetime-local" data-cp-override="' + key + '" data-cp-field="schedule" value="' + escapeHTML(ov.schedule || '') + '"></label>' +
        '</div>' +
        '<label class="field">Своё описание<textarea rows="2" data-cp-override="' + key + '" data-cp-field="description" placeholder="По умолчанию как основное">' + escapeHTML(ov.description || '') + '</textarea></label>' +
      '</div>';
    }).join('') +
    '</div></details>';
}

function crosspostPanelHTML(titleVal = '', descVal = '', schedInput = '') {
  const selected = selectedTargetsOrdered();
  if (selected.length < 2) return '';
  return '<div class="crosspost-panel" id="crosspost-panel">' +
    '<div class="cp-head"><strong>Кросс-постинг: ' + selected.length + ' площадки из 1 MP4</strong>' +
    '<label class="checkbox"><input type="checkbox" id="cp-copy-cover" name="copy_cover"' + (draftCopyCover ? ' checked' : '') + '>Копировать обложку (можно заменить отдельно)</label></div>' +
    '<div class="cp-mode-row">' +
      '<label class="cp-mode-pill' + (draftScheduleMode === 'same' ? ' active' : '') + '">' +
        '<input type="radio" name="schedule_mode" value="same"' + (draftScheduleMode === 'same' ? ' checked' : '') + '>В одно время</label>' +
      '<label class="cp-mode-pill' + (draftScheduleMode === 'stagger' ? ' active' : '') + '">' +
        '<input type="radio" name="schedule_mode" value="stagger"' + (draftScheduleMode === 'stagger' ? ' checked' : '') + '>Со сдвигом</label>' +
      '<select id="cp-stagger" name="stagger_minutes" class="cp-stagger-select"' + (draftScheduleMode === 'same' ? ' disabled' : '') + '>' +
        [15, 30, 60, 120].map(m => '<option value="' + m + '"' + (draftStaggerMinutes === m ? ' selected' : '') + '>+' + m + ' мин</option>').join('') +
      '</select>' +
    '</div>' +
    '<div class="cp-preview-list" id="cp-preview">' + crosspostPreviewHTML(titleVal, descVal, schedInput) + '</div>' +
    crosspostOverridesHTML() +
  '</div>';
}

function crosspostResultHTML() {
  if (!draftCrosspostResult) return '';
  const res = draftCrosspostResult;
  const allJobs = [res.source, ...(res.created || [])].filter(Boolean);
  const warnings = res.warnings || [];
  return '<div class="cp-result-card' + (warnings.length ? ' has-warnings' : '') + '" id="crosspost-result-card">' +
    '<strong>Создано черновиков: ' + allJobs.length + ' (единый MP4' + (res.copy_cover ? ' + обложка' : '') + ')</strong>' +
    (warnings.length
      ? '<div class="preflight-list">' + warnings.map(w => '<div class="pf-item warn">⚠ ' + escapeHTML(w) + '</div>').join('') + '</div>'
      : '') +
    '<div class="cp-result-list">' +
      allJobs.map(j => '<div class="cp-result-item">' +
        '<div class="cp-preview-left">' + pBadge(j.target) + '<span>' + escapeHTML(j.title) + '</span>' +
        '<small class="muted">' + escapeHTML(j.schedule ? stamp(j.schedule) + ' МСК' : 'без расписания') + '</small></div>' +
        '<div class="actions">' +
          button('Править', 'edit', 'data-id="' + j.id + '"') +
          (j.target === 'tiktok' ? button('Открыть в TikTok →', 'open-tt', 'data-id="' + j.id + '"', 'primary') : '') +
        '</div></div>').join('') +
    '</div></div>';
}

function syncCrosspostLiveUI() {
  const form = document.querySelector('#draft-form');
  if (!form || editing) return;
  const titleEl = form.querySelector('#draft-title');
  const descEl = form.querySelector('#draft-desc');
  const schedEl = form.querySelector('input[name="schedule"]');
  const titleLen = titleEl?.value.length || 0;
  const titleCnt = form.querySelector('#draft-title-count');
  if (titleCnt) {
    titleCnt.textContent = titleLen + ' / 100' + (titleLen > 70 ? ' (обрежется >70)' : '');
    titleCnt.classList.toggle('limit-warn', titleLen > 70);
  }
  const descLen = descEl?.value.length || 0;
  const descCnt = form.querySelector('#draft-desc-count');
  if (descCnt) {
    const ttLen = (descEl?.value.trim() ? (titleEl?.value.trim() + '\n\n' + descEl.value.trim()) : (titleEl?.value.trim() || '')).length;
    descCnt.textContent = descLen + ' симв.' + (draftTargets.has('tiktok') ? ' · TT: ' + ttLen + '/2200' : '');
    descCnt.classList.toggle('limit-warn', draftTargets.has('tiktok') && ttLen > 2200);
  }
  const preview = form.querySelector('#cp-preview');
  if (preview) preview.innerHTML = crosspostPreviewHTML(titleEl?.value || '', descEl?.value || '', schedEl?.value || '');
}

function drafts() {
  const job = data.jobs.find(row => row.id === editing);
  const currentTarget = job ? (job.target || 'youtube_ru') : draftTarget;
  const selectedList = job ? [currentTarget] : selectedTargetsOrdered();
  const isMulti = !job && selectedList.length > 1;
  const heading = job ? t('editVideoHeading') : t('newVideoHeading');
  const list = filteredDrafts();

  const platformCounts = {all: data.jobs.length};
  for (const key of TARGET_ORDER) {
    platformCounts[key] = data.jobs.filter(j => (j.target || 'youtube_ru') === key).length;
  }

  return intro(
    escapeHTML(t('navDrafts')),
    escapeHTML(t('draftsSub')),
    job ? button(escapeHTML(t('newVideoBtn')), 'new', '', 'primary') : ''
  ) +
  '<section class="panel"><div class="panel-head"><h2>' + heading + '</h2>' +
    (job ? pBadge(currentTarget) : '') + '</div>' +
    '<form class="fields" id="draft-form">' +
      '<div class="field"><span>' + escapeHTML(job ? t('wherePublish') : t('wherePublishMulti')) + '</span><div class="target-picker" id="target-picker">' +
        TARGET_ORDER.map(key => {
          const p = PLATFORMS[key];
          const checked = job ? (currentTarget === key) : draftTargets.has(key);
          const inputType = job ? 'radio' : 'checkbox';
          const inputName = job ? 'target' : 'targets';
          return '<label class="target-opt ' + key + (checked ? ' selected' : '') + '">' +
            '<input type="' + inputType + '" name="' + inputName + '" value="' + key + '"' + (checked ? ' checked' : '') + '>' +
            '<span class="p-icon ' + key + '">' + p.icon + '</span>' +
            '<span><strong>' + p.label + '</strong><small>' + escapeHTML(p.desc) + '</small></span></label>';
        }).join('') +
      '</div><p class="hint" id="target-hint">' + escapeHTML(isMulti ? t('crosspostModeHint') : draftsTargetHint(currentTarget)) + '</p></div>' +
      (!job ? '<div id="crosspost-slot">' + crosspostPanelHTML('', '', calPrefillSchedule || '') + '</div>' : '') +
      '<div class="composer-grid">' +
        '<div class="dropzone" id="video-dropzone">' +
          (job?.video
            ? '<video class="dropzone-preview" controls preload="metadata" playsinline src="/api/drafts/' + encodeURIComponent(job.id) + '/preview"></video>'
            : '<div class="empty-box"><strong>' + escapeHTML(t('mp4BoxTitle')) + '</strong>' + escapeHTML(t('mp4BoxSub')) + '</div>') +
          '<label class="field">' + escapeHTML(t('videoFileLabel')) + '<input type="file" name="video" accept="video/mp4,.mp4"></label>' +
          (job?.cover ? '<img class="dropzone-cover" id="draft-cover-preview" src="/api/drafts/' + encodeURIComponent(job.id) + '/cover?v=' + escapeHTML(job.version || 1) + '" alt="' + escapeHTML(t('coverAlt')) + '">' : '') +
          '<label class="field">' + escapeHTML(t('coverFileLabel')) + '<input type="file" name="cover" accept=".jpg,.jpeg,.png"></label>' +
          (job?.video && job.state === 'draft'
            ? '<div class="actions">' + button('🎞 ' + escapeHTML(t('pickCoverBtn')), 'pick-cover-frames', 'data-id="' + escapeHTML(job.id) + '"') + '</div>' +
              '<div id="cover-frames-slot">' + coverFramesHTML(job.id) + '</div>'
            : '') +
          (job?.crosspost_group ? '<p class="hint">' + escapeHTML(t('coverSingleNote')) + '</p>' : '') +
        '</div>' +
        '<div class="fields">' +
          '<label class="field"><div class="field-head"><span>' + escapeHTML(t('titleLabel')) + '</span><small id="draft-title-count">' +
            (job?.title?.length || 0) + ' / 100</small></div>' +
            '<input name="title" id="draft-title" maxlength="100" required placeholder="' + escapeHTML(t('titlePlaceholder')) + '" value="' + escapeHTML(job?.title) + '"></label>' +
          '<label class="field"><div class="field-head"><span>' + escapeHTML(t('descLabel')) + '</span><small id="draft-desc-count">' +
            (job?.description?.length || 0) + escapeHTML(t('charsShort')) + '</small></div>' +
            '<textarea name="description" id="draft-desc" rows="4" placeholder="' + escapeHTML(t('descPlaceholder')) + '">' + escapeHTML(job?.description) + '</textarea></label>' +
          '<div class="two">' +
            '<label class="field">' + escapeHTML(t('privacyLabel')) + '<select name="privacy">' + Object.entries(dest).map(([key, name]) =>
              '<option value="' + key + '"' + ((job?.privacy || 'public') === key ? ' selected' : '') + '>' + name + '</option>'
            ).join('') + '</select></label>' +
            '<label class="field">' + escapeHTML(t('scheduleLabel')) + '<input type="datetime-local" name="schedule" value="' +
              escapeHTML(job ? moscowInput(job.schedule) : (calPrefillSchedule || '')) + '"></label>' +
          '</div>' +
          '<label class="field">' + escapeHTML(t('tagsLabel')) + '<input name="tags" placeholder="' + escapeHTML(t('tagsPlaceholder')) + '" value="' +
            escapeHTML((job?.tags || []).join(', ')) + '"></label>' +
          '<div class="two">' +
            '<label class="checkbox"><input type="checkbox" name="audience"' + (job?.audience ? ' checked' : '') + '>' + escapeHTML(t('audienceLabel')) + '</label>' +
            '<label class="checkbox"><input type="checkbox" name="notify"' + ((job?.notify ?? 1) ? ' checked' : '') + '>' + escapeHTML(t('notifyLabel')) + '</label>' +
          '</div>' +
          '<div class="actions">' +
            '<button class="button primary" type="submit" id="draft-submit-btn">' + escapeHTML(isMulti ? t('createNDrafts', {n: selectedList.length}) : t('saveDraftBtn')) + '</button>' +
            (job ? button(escapeHTML(t('preflightBtn')), 'preflight', 'data-id="' + job.id + '"') : '') +
            (job?.video && job.state === 'draft' ? button(escapeHTML(t('crosspostBtn')) + ' →', 'open-crosspost', 'data-id="' + job.id + '"') : '') +
            (job?.video && currentTarget === 'tiktok' ? button(escapeHTML(t('openTtBtn')), 'open-tt', 'data-id="' + job.id + '"') : '') +
            (job?.video && currentTarget !== 'tiktok' && job.state === 'draft'
              ? button(escapeHTML(t('publishBtn')), 'upload', 'data-id="' + job.id + '"', currentTarget === 'vk' ? 'vk-btn' : '') : '') +
            (job?.video ? '<a class="button secondary" download href="/api/drafts/' + encodeURIComponent(job.id) + '/download">' + escapeHTML(t('downloadMp4')) + '</a>' : '') +
          '</div>' +
          '<div id="preflight-box">' + preflightHTML() + '</div>' +
          '<div id="crosspost-result-box">' + crosspostResultHTML() + '</div>' +
        '</div>' +
      '</div>' +
    '</form></section>' +
  '<section class="panel"><div class="panel-head"><h2>' + escapeHTML(t('queueHeading')) + '</h2>' +
    '<div class="actions">' + button(escapeHTML(t('syncStatusesBtn')), 'sync') + '</div></div>' +
    '<div class="filter-bar">' +
      '<div class="pill-row">' +
        [['all', t('filterAll')], ...TARGET_ORDER.map(k => [k, PLATFORMS[k].label])].map(([key, label]) =>
          '<button type="button" class="filter-pill ' + (draftFilterPlatform === key ? 'active' : '') +
          '" data-filter-platform="' + key + '">' + escapeHTML(label) + ' <span>' + (platformCounts[key] || 0) + '</span></button>'
        ).join('') +
      '</div>' +
      '<input type="search" class="search-input" id="draft-search" placeholder="' + escapeHTML(t('searchPlaceholder')) + '" value="' + escapeHTML(draftSearch) + '">' +
    '</div>' +
    '<div class="pill-row section-gap">' +
      [['all', t('stFilterAll')], ['draft', t('stFilterDraft')], ['active', t('stFilterActive')], ['done', t('stFilterDone')]].map(([key, label]) =>
        '<button type="button" class="filter-pill ' + (draftFilterState === key ? 'active' : '') +
        '" data-filter-state="' + key + '">' + escapeHTML(label) + '</button>'
      ).join('') +
    '</div>' +
    '<div id="job-list" class="section-gap">' + jobsHTML(list, 'drafts') + '</div></section>';
}

function ytChannelsStripHTML() {
  const ru = platforms?.youtube_ru;
  const en = platforms?.youtube_en;
  return '<div class="grid-2">' +
    '<div class="panel"><div class="panel-head"><div class="plat-card-title"><span class="p-icon youtube_ru">▶</span><h2>YouTube RU</h2></div>' +
      '<span class="status ' + (ru?.ready ? 'good' : 'warn') + '">' + escapeHTML(ru?.ready ? t('connected') : t('notConnected')) + '</span></div>' +
      '<p class="muted">' + escapeHTML(ru?.detail || t('ytRuFallbackHint')) + '</p></div>' +
    '<div class="panel"><div class="panel-head"><div class="plat-card-title"><span class="p-icon youtube_en">▶</span><h2>YouTube EN</h2></div>' +
      '<span class="status ' + (en?.ready ? 'good' : 'warn') + '">' + escapeHTML(en?.ready ? t('connected') : t('notConnected')) + '</span></div>' +
      '<p class="muted">' + escapeHTML(en?.detail || t('ytEnFallbackHint')) + '</p></div>' +
  '</div>';
}

function analytics() {
  const end = new Date();
  const start = new Date(Date.now() - 13 * 86400000);
  return intro('YouTube', 'Статус RU/EN каналов, первые 24 часа Shorts и отчёты аналитики.', button('Обновить замеры', 'sync')) +
    '<div id="yt-channels-strip">' + ytChannelsStripHTML() + '</div>' +
    '<section class="panel section-gap"><div class="panel-head"><h2>Первые 24 часа</h2></div>' + firstDayTable() + '</section>' +
    '<section class="panel"><div class="panel-head"><h2>Отчёт YouTube Analytics</h2></div><form class="filters analytics" id="analytics-form">' +
    '<label class="field">С даты<input type="date" name="start" value="' + start.toISOString().slice(0, 10) + '" required></label>' +
    '<label class="field">По дату<input type="date" name="end" value="' + end.toISOString().slice(0, 10) + '" required></label>' +
    '<label class="field">Видео (ID)<input name="video" pattern="[A-Za-z0-9_-]{11}" placeholder="Весь канал"></label>' +
    '<button class="button primary">Получить отчёт</button><label class="checkbox"><input name="retention" type="checkbox">Кривая удержания</label></form>' +
    '<div id="analysis-result"></div></section><section class="panel"><div class="panel-head"><h2>Свежие загрузки канала</h2>' +
    button('Получить список', 'channel') + '</div><div id="channel-result"></div></section>';
}

function table(head, rows) {
  if (!rows.length) return notice('Пока нет данных за этот период.');
  return '<div class="table-wrap"><table><thead><tr>' + head.map(x => '<th>' + escapeHTML(x) + '</th>').join('') +
    '</tr></thead><tbody>' + rows.map(row => '<tr>' + row.map(cell => '<td>' + cell + '</td>').join('') + '</tr>').join('') +
    '</tbody></table></div>';
}

function firstDayTable() {
  const jobs = data.jobs.filter(job => job.published && job.youtube_id);
  return table(['Ролик', 'Конец суток · МСК', 'Просмотры', 'Время замера · МСК'], jobs.map(job => [
    '<a target="_blank" rel="noopener" href="' + shortLink(job.youtube_id) + '">' + escapeHTML(job.title) + '</a>',
    stamp(job.cutoff), fmt(job.firstDay?.views), job.firstDay ? stamp(job.firstDay.checked) :
      Date.parse(job.cutoff) > Date.now() ? '<span class="muted">Ожидается</span>' : '<span class="muted">Нет среза рядом с отметкой</span>'
  ])) + '<p class="hint section-gap">Студия снимает счётчики примерно каждые 4–5 минут, пока запущена. В таблицу попадает замер в пределах 5 минут от отметки суток.</p>';
}

function vkHeroHTML() {
  const acct = vkMeta.account;
  const connected = vkMeta.connected;
  return '<div class="vk-hero">' +
    '<div class="vk-hero-left"><span class="p-icon vk">VK</span><div>' +
      '<h2>' + escapeHTML(connected ? (acct?.name || t('vkCommunityFallback')) : t('vkDisconnectedTitle')) + '</h2>' +
      '<p class="hint">' + (connected && acct?.url
        ? '<a target="_blank" rel="noopener" href="' + escapeHTML(acct.url) + '">' + escapeHTML(acct.url) + ' ↗</a> · club' + escapeHTML(acct.group_id)
        : escapeHTML(t('vkDisconnectedSub'))) + '</p>' +
    '</div></div>' +
    '<div class="vk-hero-badges">' +
      '<span class="status ' + (connected ? 'good' : 'warn') + '">' + escapeHTML(connected ? t('connected') : t('vkTokenRequired')) + '</span>' +
      '<span class="status info">' + escapeHTML(t('vkWallpostBadge')) + '</span>' +
      (vkMeta.auto_refresh ? '<span class="status good">auto-refresh</span>' : '') +
      (connected ? '' : '<a class="button small vk-btn" href="#settings">' + escapeHTML(t('vkConfigureBtn')) + '</a>') +
    '</div></div>';
}

function vkPage() {
  const vkJobs = data.jobs.filter(j => (j.target || 'youtube_ru') === 'vk');
  const vkDrafts = vkJobs.filter(j => j.state === 'draft' && j.video);
  const options = vkDrafts.map(j =>
    '<option value="' + escapeHTML(j.id) + '">' + escapeHTML((j.title || j.id).slice(0, 72)) + '</option>'
  ).join('');

  return intro(
    escapeHTML(t('navVk')),
    escapeHTML(t('vkPageSub')),
    button(escapeHTML(t('vkNewVideoBtn')), 'new-for', 'data-target="vk"', 'vk-btn')
  ) +
  '<div id="vk-hero-slot">' + vkHeroHTML() + '</div>' +
  '<section class="panel section-gap"><div class="panel-head"><h2>' + escapeHTML(t('vkQuickPublish')) + '</h2>' +
    '<span class="muted">' + escapeHTML(t('vkReadyDrafts')) + vkDrafts.length + '</span></div>' +
    (vkDrafts.length ? (
      '<div class="composer-grid">' +
        '<video id="vk-preview" class="dropzone-preview" controls preload="metadata" playsinline></video>' +
        '<div class="fields">' +
          '<label class="field">' + escapeHTML(t('vkPickDraft')) + '<select id="vk-job">' + options + '</select></label>' +
          '<p class="line-note info">' + escapeHTML(t('vkSaveNote')) + '</p>' +
          '<div class="actions">' +
            button(escapeHTML(t('vkPublishBtn')), 'vk-publish-selected', '', 'vk-btn') +
            button(escapeHTML(t('editBtn')), 'vk-edit-selected') +
          '</div>' +
        '</div>' +
      '</div>'
    ) : (
      '<div class="empty-box"><strong>' + escapeHTML(t('vkEmptyTitle')) + '</strong>' +
      escapeHTML(t('vkEmptySub')) + '</div>'
    )) +
  '</section>' +
  '<section class="panel"><div class="panel-head"><h2>' + escapeHTML(t('vkQueueHeading')) + '</h2>' +
    '<span class="muted">' + escapeHTML(t('totalLabel')) + vkJobs.length + '</span></div>' +
    jobsHTML(vkJobs, 'vk') + '</section>';
}

function syncVKPreview() {
  const sel = document.querySelector('#vk-job');
  const vid = document.querySelector('#vk-preview');
  if (!sel || !vid || !sel.value) return;
  if (vid.dataset.jobId !== sel.value) {
    vid.dataset.jobId = sel.value;
    vid.src = '/api/drafts/' + encodeURIComponent(sel.value) + '/preview';
  }
}

function tiktok() {
  const readyJobs = data.jobs.filter(j => j.video);
  const options = readyJobs.map(j => {
    const tag = ' [' + pMeta(j.target).short + ']';
    const selected = ttPreferredJobId && j.id === ttPreferredJobId ? ' selected' : '';
    return '<option value="' + escapeHTML(j.id) + '"' + selected + '>' + escapeHTML((j.title || j.id).slice(0, 72) + tag) + '</option>';
  }).join('');
  return intro('TikTok', 'Публикация по правилам Content Posting API и аналитика аккаунта.', button('Снять замер', 'tt-sync')) +
    '<section class="panel" id="tt-composer"><div class="panel-head"><h2>Публикация в TikTok</h2>' +
    '<span class="status" id="tt-scope-status">Проверка…</span></div>' +
    '<div class="tt-creator" id="tt-creator"><span class="muted">Загрузка данных автора из TikTok API…</span></div>' +
    (readyJobs.length ? (
      '<form class="fields section-gap" id="tt-post-form">' +
      '<div class="tt-grid">' +
        '<div class="tt-preview-col">' +
          '<label class="field">Видео из «Кадра»<select id="tt-job" name="jobId" required>' + options + '</select></label>' +
          '<video id="tt-video" class="tt-video-preview section-gap" controls preload="metadata" playsinline></video>' +
          '<p class="hint" id="tt-dur-note"></p>' +
        '</div>' +
        '<div class="fields">' +
          '<label class="field"><div class="field-head"><span>Подпись / заголовок (можно редактировать)</span>' +
            '<small id="tt-char-count">0 / 2200</small></div>' +
            '<textarea id="tt-caption" name="title" rows="3" maxlength="2200" required></textarea></label>' +
          '<div id="tt-caption-warn" class="tt-warn-box" hidden></div>' +
          '<label class="field">Видимость ролика (выберите вручную)<select id="tt-privacy" name="privacy_level" required>' +
            '<option value="" disabled selected>— Выберите видимость —</option></select></label>' +
          '<div class="tt-checks"><strong>Разрешить пользователям:</strong>' +
            '<label class="checkbox"><input type="checkbox" id="tt-allow-comment" name="allow_comment"> Комментарии (Comment)</label>' +
            '<label class="checkbox"><input type="checkbox" id="tt-allow-duet" name="allow_duet"> Дуэты (Duet)</label>' +
            '<label class="checkbox"><input type="checkbox" id="tt-allow-stitch" name="allow_stitch"> Сшивание (Stitch)</label>' +
          '</div>' +
          '<div class="tt-checks">' +
            '<label class="checkbox"><input type="checkbox" id="tt-disclosure" name="commercial_disclosure"> <strong>Раскрыть коммерческий контент (Disclose video content)</strong></label>' +
            '<div id="tt-disclosure-opts" class="tt-subchecks" hidden>' +
              '<label class="checkbox"><input type="checkbox" id="tt-brand-organic" name="brand_organic"> Ваш бренд (Your brand — продвигаете свой проект)</label>' +
              '<label class="checkbox"><input type="checkbox" id="tt-brand-content" name="brand_content"> Брендированный контент (Branded content — оплачено третьим лицом)</label>' +
              '<p class="hint" id="tt-disclosure-note"></p>' +
            '</div>' +
          '</div>' +
          '<label class="checkbox"><input type="checkbox" id="tt-music" name="music_confirmed" required> ' +
            '<span>Публикуя видео, я подтверждаю согласие с <a target="_blank" rel="noopener" href="https://www.tiktok.com/legal/page/global/music-usage-confirmation/en">TikTok Music Usage Confirmation</a>.</span></label>' +
          '<div class="actions">' +
            '<button class="button primary" type="submit" id="tt-btn-direct" disabled>Опубликовать в TikTok</button>' +
            '<button class="button" type="button" data-action="tt-post-inbox" id="tt-btn-inbox" disabled>Отправить в черновики (Inbox)</button>' +
          '</div>' +
          '<p class="hint">После отправки обработка видео в TikTok может занять несколько минут. Без аудита приложения публичный аккаунт принимает ролики через черновики Inbox.</p>' +
          '<div id="tt-post-result"></div>' +
        '</div>' +
      '</div></form>'
    ) : '<div class="empty-box"><strong>В «Кадре» пока нет черновиков с MP4</strong>Создайте ролик в разделе «Публикации» и прикрепите видео.</div>') +
    '</section>' +
    '<section class="panel"><div class="panel-head"><h2>Последние замеры</h2><span class="muted" id="tt-account"></span></div><div id="tt-result"></div>' +
    '<div class="actions section-gap"><a class="button small" href="/tiktok-history.csv">Скачать историю CSV</a><span class="hint">API-замер раз в час, пока открыта студия.</span></div></section>' +
    '<section class="panel"><div class="panel-head"><h2>Импорт метрик</h2><a class="text-link" href="/tiktok-template.csv">Шаблон CSV</a></div>' +
    '<p class="hint">Перенесите метрики из TikTok Studio в шаблон. Среднее время указывается в секундах, досмотры в процентах.</p>' +
    '<form class="list-controls section-gap" id="tt-csv"><label class="field">CSV-файл<input type="file" name="csv" accept=".csv,.tsv" required></label>' +
    '<label class="field">Дата замера · МСК<input type="datetime-local" name="checked"></label><button class="button primary">Импортировать</button></form></section>';
}

function syncTikTokComposerUI() {
  const selJob = document.querySelector('#tt-job');
  const cap = document.querySelector('#tt-caption');
  const cnt = document.querySelector('#tt-char-count');
  const vid = document.querySelector('#tt-video');
  const priv = document.querySelector('#tt-privacy');
  const disc = document.querySelector('#tt-disclosure');
  const discOpts = document.querySelector('#tt-disclosure-opts');
  const bOrg = document.querySelector('#tt-brand-organic');
  const bCnt = document.querySelector('#tt-brand-content');
  const dNote = document.querySelector('#tt-disclosure-note');
  const music = document.querySelector('#tt-music');
  const btnDirect = document.querySelector('#tt-btn-direct');
  const btnInbox = document.querySelector('#tt-btn-inbox');
  if (!selJob || !priv || !music) return;

  if (cnt && cap) cnt.textContent = cap.value.length + ' / 2200';
  if (disc && discOpts) discOpts.hidden = !disc.checked;

  const isBranded = Boolean(disc?.checked && bCnt?.checked);
  const selfOpt = priv.querySelector('option[value="SELF_ONLY"]');
  if (selfOpt) {
    selfOpt.disabled = isBranded;
    if (isBranded && priv.value === 'SELF_ONLY') priv.value = '';
  }
  if (dNote) {
    if (disc?.checked && bCnt?.checked) {
      dNote.textContent = 'Ролик будет помечен как «Paid partnership». Видимость «Только я» недоступна.';
    } else if (disc?.checked && bOrg?.checked) {
      dNote.textContent = 'Ролик будет помечен как «Promotional content».';
    } else if (disc?.checked) {
      dNote.textContent = 'Выберите хотя бы один вариант выше.';
    } else {
      dNote.textContent = '';
    }
  }
  if (vid && selJob.value && vid.dataset.jobId !== selJob.value) {
    vid.dataset.jobId = selJob.value;
    vid.src = '/api/drafts/' + encodeURIComponent(selJob.value) + '/preview';
    const job = data.jobs.find(j => j.id === selJob.value);
    if (job && cap && !cap.dataset.touched) {
      const fullCap = (job.description ? (job.title || '') + '\n\n' + job.description : (job.title || '')).trim();
      cap.value = (job.title || '').slice(0, 2200);
      if (cnt) cnt.textContent = cap.value.length + ' / 2200';
      const warnBox = document.querySelector('#tt-caption-warn');
      if (warnBox) {
        if (fullCap.length > 2200) {
          warnBox.hidden = false;
          warnBox.textContent = 'Внимание: полный текст ролика (заголовок + описание) занимает ' + fullCap.length + ' / 2200 символов. Проверьте и сократите подпись перед отправкой в TikTok.';
        } else {
          warnBox.hidden = true;
          warnBox.textContent = '';
        }
      }
    }
  }
  const discValid = !disc?.checked || bOrg?.checked || bCnt?.checked;
  if (btnDirect) {
    btnDirect.disabled = !(ttCreatorInfo?.can_publish && selJob.value && priv.value && music.checked && discValid);
  }
  if (btnInbox) {
    btnInbox.disabled = !(ttCreatorInfo?.can_inbox && selJob.value && music.checked);
  }
}

async function loadTikTokCreator() {
  const box = document.querySelector('#tt-creator');
  const badge = document.querySelector('#tt-scope-status');
  const priv = document.querySelector('#tt-privacy');
  if (!box || !badge) return;
  try {
    ttCreatorInfo = await request('/api/tiktok/creator-info');
    badge.className = 'status ' + (ttCreatorInfo.can_publish ? 'good' : 'warn');
    badge.textContent = (ttCreatorInfo.can_publish && ttCreatorInfo.can_inbox)
      ? 'publish + inbox' : (ttCreatorInfo.can_publish ? 'publish' : (ttCreatorInfo.can_inbox ? 'inbox only' : 'read-only'));
    const avatar = ttCreatorInfo.creator_avatar_url
      ? '<img class="tt-avatar" src="' + escapeHTML(ttCreatorInfo.creator_avatar_url) + '" alt="avatar">' : '';
    const maxSec = ttCreatorInfo.max_video_post_duration_sec || 0;
    box.innerHTML = avatar + '<div><strong>' + escapeHTML(ttCreatorInfo.creator_nickname || ttCreatorInfo.creator_username) +
      '</strong><div class="hint">@' + escapeHTML(ttCreatorInfo.creator_username) +
      (maxSec ? ' · Макс. длина: ' + maxSec + ' с' : '') + '</div></div>';
    if (priv) {
      priv.innerHTML = '<option value="" disabled selected>— Выберите видимость —</option>' +
        (ttCreatorInfo.privacy_level_options || []).map(opt =>
          '<option value="' + escapeHTML(opt) + '">' + escapeHTML(TT_PRIVACY_LABELS[opt] || opt) + '</option>'
        ).join('');
    }
    const cmt = document.querySelector('#tt-allow-comment');
    const duet = document.querySelector('#tt-allow-duet');
    const stitch = document.querySelector('#tt-allow-stitch');
    if (cmt && ttCreatorInfo.comment_disabled) { cmt.checked = false; cmt.disabled = true; }
    if (duet && ttCreatorInfo.duet_disabled) { duet.checked = false; duet.disabled = true; }
    if (stitch && ttCreatorInfo.stitch_disabled) { stitch.checked = false; stitch.disabled = true; }
    const durNote = document.querySelector('#tt-dur-note');
    if (durNote && maxSec) durNote.textContent = 'Ограничение аккаунта TikTok: до ' + maxSec + ' сек.';
    syncTikTokComposerUI();
  } catch (error) {
    ttCreatorInfo = null;
    badge.className = 'status warn';
    badge.textContent = 'Недоступно';
    box.innerHTML = '<span class="hint">' + escapeHTML(error.message) + '</span>';
  }
}

async function fillTikTok() {
  const container = document.querySelector('#tt-result');
  if (!container) return;
  loadTikTokCreator();
  syncTikTokComposerUI();
  ttPreferredJobId = null;
  const {rows, profile} = await request('/api/tiktok/data');
  document.querySelector('#tt-account').textContent = profile.account?.name || 'Аккаунт не подключён';
  container.innerHTML = table(['Ролик', 'Просм.', 'Лайки', 'Комм.', 'Поделились', 'Ср. просмотр, с', 'Досмотр, %', 'Замер'], rows.map(row => {
    const title = escapeHTML(row.title || row.video);
    const url = ttLink(row.url);
    return [
      (url ? '<a target="_blank" rel="noopener" href="' + escapeHTML(url) + '">' + title + '</a>' : title) +
        '<div class="hint">' + (row.source === 'csv' ? 'CSV' : 'TikTok API') + '</div>',
      fmt(row.views), fmt(row.likes), fmt(row.comments), fmt(row.shares), fmt(row.avg_watch),
      fmt(row.completion), stamp(row.checked)
    ];
  }));
}

function ideas() {
  return intro('Поиск тем', 'Недавние короткие видео из выдачи YouTube для новых идей.') +
    '<section class="panel"><form class="filters" id="trend-form"><label class="field">Тема<input name="q" value="физика бытовые опыты" maxlength="120" required></label>' +
    '<label class="field">Период<select name="days"><option value="7">7 дней</option><option value="14" selected>14 дней</option><option value="30">30 дней</option></select></label>' +
    '<label class="field">Язык<select name="lang"><option value="ru">Русский</option><option value="en">Английский</option></select></label>' +
    '<button class="button primary">Найти видео</button></form><p class="hint section-gap">Результаты отсортированы по просмотрам (ролики до 3 минут).</p><div id="trend-result"></div></section>' +
    '<section class="panel"><div class="panel-head"><h2>Сохранённые идеи</h2></div><div id="saved-ideas"></div></section>';
}

function trendTable(rows) {
  trendRows = new Map(rows.map(row => [row.id, row]));
  if (!rows.length) return notice('YouTube не вернул коротких видео по этой теме.');
  return '<div class="table-wrap section-gap"><table><thead><tr><th>Видео</th><th>Просмотры</th><th>Длина</th><th></th></tr></thead><tbody>' +
    rows.map(row => {
      const thumb = thumbURL(row.thumbnail);
      return '<tr><td><div class="trend-preview">' + (thumb ? '<img loading="lazy" src="' + escapeHTML(thumb) + '" alt="">' : '') +
        '<div><a href="' + shortLink(row.id) + '" target="_blank" rel="noopener">' + escapeHTML(row.title) +
        '</a><span class="muted">' + escapeHTML(row.channel) + ' · ' + stamp(row.published) + '</span></div></div></td><td>' +
        fmt(row.views) + '</td><td>' + fmt(row.duration) + ' с</td><td>' +
        button('Сохранить', 'idea', 'data-id="' + row.id + '"') + '</td></tr>';
    }).join('') + '</tbody></table></div>';
}

async function fillIdeas() {
  const container = document.querySelector('#saved-ideas');
  if (!container) return;
  const {rows} = await request('/api/ideas');
  container.innerHTML = rows.length ? rows.map(row =>
    '<div class="job-row"><div class="job-thumb" aria-hidden="true">⌕</div>' +
    '<div><h3><a href="' + shortLink(row.video_id) + '" target="_blank" rel="noopener">' +
      escapeHTML(row.title || row.video_id) + ' ↗</a></h3>' +
    '<div class="job-meta"><span>' + escapeHTML(row.channel) + '</span></div></div>' +
    '<div class="right">' + button('В черновик', 'idea-to-draft', 'data-title="' + escapeHTML(row.title || '') + '"') + '</div></div>'
  ).join('') : '<div class="empty-box"><strong>Сохранённых идей пока нет</strong>Найдите видео выше и нажмите «Сохранить».</div>';
}

function settingsCardsHTML() {
  const g = data.google;
  const tk = data.tiktok;
  const en = platforms?.youtube_en;
  const vk = vkMeta;
  const redirect = location.origin + '/oauth/tiktok';

  return (
    '<section class="panel"><div class="panel-head"><div class="plat-card-title"><span class="p-icon youtube_ru">▶</span><h2>YouTube RU</h2></div>' +
      '<span class="status ' + (g.hasAccess ? 'good">' + escapeHTML(t('connected')) : '">' + escapeHTML(t('notConnected'))) + '</span></div>' +
      '<form class="fields" id="google-settings">' +
        '<label class="field">' + escapeHTML(t('ytChannelId')) + '<input name="target" required pattern="UC[A-Za-z0-9_-]{22}" value="' + escapeHTML(g.target) + '"></label>' +
        '<label class="field">' + escapeHTML(t('ytApiKey')) + '<input name="apiKey" type="password" autocomplete="off" placeholder="' +
          escapeHTML(g.hasKey ? t('keySaved') : t('keyOptional')) + '"></label>' +
        '<label class="field">' + escapeHTML(t('oauthJsonDesktop')) + '<input type="file" name="oauth" accept=".json,application/json"></label>' +
        '<details><summary class="hint">' + escapeHTML(t('oauthManualDetails')) + '</summary><div class="fields section-gap">' +
          '<label class="field">OAuth Client ID<input name="clientId" autocomplete="off"></label>' +
          '<label class="field">OAuth Client Secret<input name="clientSecret" type="password" autocomplete="off"></label></div></details>' +
        '<div class="actions"><button class="button primary">' + escapeHTML(t('saveBtn')) + '</button>' +
          '<button class="button" type="button" data-action="google-connect"' + (g.hasOAuth ? '' : ' disabled') + '>' + escapeHTML(t('googleLoginBtn')) + '</button></div>' +
        '<p class="hint">' + escapeHTML(t('ytCloudHint')) + ' <a target="_blank" rel="noopener" href="https://console.cloud.google.com/apis/dashboard">Google Cloud</a></p>' +
      '</form></section>' +

    '<section class="panel"><div class="panel-head"><div class="plat-card-title"><span class="p-icon vk">VK</span><h2>' + escapeHTML(t('vkHeading')) + '</h2></div>' +
      '<span class="status ' + (vk.connected ? 'good">' + escapeHTML(t('connected')) : 'warn">' + escapeHTML(t('waitingToken'))) + '</span></div>' +
      '<form class="fields" id="vk-settings">' +
        (vk.connected ? '<p class="hint">' + escapeHTML(t('vkActiveCommunity')) + ' <strong>' + escapeHTML(vk.account?.name || '') + '</strong> (club' +
          escapeHTML(vk.account?.group_id || '') + ')' + (vk.auto_refresh ? ' · ' + escapeHTML(t('vkAutoRefreshOn')) : '') + '</p>' : '') +
        '<label class="field">' + escapeHTML(t('vkGroupId')) + '<input name="group_id" required pattern="[0-9]+" value="' +
          escapeHTML(vk.account?.group_id || '') + '" placeholder="' + escapeHTML(t('vkGroupPlaceholder')) + '"></label>' +
        '<label class="field">' + escapeHTML(t('vkTokenLabel')) + '<input name="token" type="password" required autocomplete="off" placeholder="' +
          escapeHTML(vk.connected ? t('vkTokenUpdate') : 'vk1.a.…') + '"></label>' +
        '<details><summary class="hint">' + escapeHTML(t('vkRefreshDetails')) + '</summary><div class="fields section-gap">' +
          '<label class="field">Refresh Token<input name="refresh_token" type="password" autocomplete="off"></label>' +
          '<label class="field">Device ID<input name="device_id" autocomplete="off"></label></div></details>' +
        '<div class="actions"><button class="button vk-btn">' + escapeHTML(t('vkSaveBtn')) + '</button></div>' +
        '<p class="hint">' + escapeHTML(t('vkWallpostHint')) + '</p>' +
      '</form></section>' +

    '<section class="panel"><div class="panel-head"><div class="plat-card-title"><span class="p-icon youtube_en">▶</span><h2>YouTube EN</h2></div>' +
      '<span class="status ' + (en?.ready ? 'good">' + escapeHTML(t('connected')) : '">' + escapeHTML(t('notConnected'))) + '</span></div>' +
      '<form class="fields" id="yt-en-settings">' +
        '<p class="hint">' + escapeHTML(en?.ready ? t('ytEnActive') + en.detail : t('ytEnImportHint')) + '</p>' +
        '<label class="field">' + escapeHTML(t('wizEnPickFile')) + '<input type="file" name="token_file" accept=".json,application/json"></label>' +
        '<details><summary class="hint">' + escapeHTML(t('wizEnPathDetails')) + '</summary><div class="section-gap">' +
          '<label class="field">' + escapeHTML(t('ytEnPathLabel')) + '<input name="token_path" placeholder="C:\\path\\to\\youtube_en_token.json"></label></div></details>' +
        '<div class="actions"><button class="button primary">' + escapeHTML(t('importTokenBtn')) + '</button></div>' +
        '<p class="hint">' + escapeHTML(t('ytEnDpapiHint')) + '</p>' +
      '</form></section>' +

    '<section class="panel"><div class="panel-head"><div class="plat-card-title"><span class="p-icon tiktok">♪</span><h2>TikTok</h2></div>' +
      '<span class="status ' + (tk.account ? 'good">' + escapeHTML(tk.account.name || t('connected')) : '">' + escapeHTML(t('waitingConnect'))) + '</span></div>' +
      '<form class="fields" id="tiktok-settings">' +
        '<label class="field">Client key<input name="key" type="password" required autocomplete="off" placeholder="' +
          escapeHTML(tk.configured ? t('keySaved') : '') + '"></label>' +
        '<label class="field">Client secret<input name="secret" type="password" required autocomplete="off"></label>' +
        '<div class="field"><span>' + escapeHTML(t('ttRedirectLabel')) + '</span>' +
          '<div class="copy-row"><code>' + escapeHTML(redirect) + '</code>' +
          button(escapeHTML(t('copyBtn')), 'copy-text', 'data-text="' + escapeHTML(redirect) + '"') + '</div></div>' +
        '<div class="actions"><button class="button primary">' + escapeHTML(t('saveBtn')) + '</button>' +
          '<button type="button" class="button" data-action="tiktok-connect"' + (tk.configured ? '' : ' disabled') + '>' + escapeHTML(t('ttLoginBtn')) + '</button></div>' +
        '<p class="hint">' + escapeHTML(t('ttHint')) + ' <a target="_blank" rel="noopener" href="https://developers.tiktok.com/">TikTok for Developers</a></p>' +
      '</form></section>'
  );
}

function coverFramesHTML(jobId) {
  if (!draftCoverFrames || draftCoverFramesFor !== jobId) return '';
  if (!draftCoverFrames.available) {
    return '<div class="frame-picker"><p class="hint">' + escapeHTML(draftCoverFrames.error || 'FFmpeg недоступен.') + '</p></div>';
  }
  const frames = draftCoverFrames.frames || [];
  if (!frames.length) return '';
  return '<div class="frame-picker">' +
    '<div class="frame-picker-head"><strong>' + escapeHTML(t('pickFrameHint')) + '</strong>' +
      '<div class="actions">' +
        button(escapeHTML(t('refreshFramesBtn')), 'pick-cover-frames', 'data-id="' + escapeHTML(jobId) + '" data-refresh="1"', 'secondary') +
        button(escapeHTML(t('frameClose')), 'close-cover-frames', '', 'secondary') +
      '</div></div>' +
    '<div class="frame-grid">' +
      frames.map(f =>
        '<button type="button" class="frame-card" data-action="use-cover-frame" data-id="' + escapeHTML(jobId) + '" data-index="' + f.index + '" title="' + escapeHTML(t('useFrameBtn')) + '">' +
          '<img src="' + escapeHTML(f.url) + '" alt="' + escapeHTML(f.label) + '">' +
          '<span class="frame-time">' + escapeHTML(f.label) + '</span>' +
        '</button>'
      ).join('') +
    '</div></div>';
}

function prefsCardHTML() {
  return '<section class="panel"><div class="panel-head"><h2>' + escapeHTML(t('prefsTitle')) + '</h2></div>' +
    '<form class="prefs-grid" id="prefs-form">' +
      '<div class="prefs-name-row">' +
        '<label class="field">' + escapeHTML(t('prefsProfile')) +
          '<input name="profile_name" maxlength="40" required value="' + escapeHTML(prefs.profile_name || 'Empath') + '"></label>' +
        '<button class="button primary" type="submit">' + escapeHTML(t('prefsSave')) + '</button>' +
      '</div>' +
      '<div class="prefs-field"><span>' + escapeHTML(t('prefsTheme')) + '</span>' +
        '<div class="seg-group">' +
          '<button type="button" class="seg-btn' + (prefs.theme !== 'light' ? ' active' : '') + '" data-action="set-theme" data-theme="dark">' + escapeHTML(t('themeDark')) + '</button>' +
          '<button type="button" class="seg-btn' + (prefs.theme === 'light' ? ' active' : '') + '" data-action="set-theme" data-theme="light">' + escapeHTML(t('themeLight')) + '</button>' +
        '</div></div>' +
      '<div class="prefs-field"><span>' + escapeHTML(t('prefsLang')) + '</span>' +
        '<div class="seg-group">' +
          '<button type="button" class="seg-btn' + (prefs.lang !== 'en' ? ' active' : '') + '" data-action="set-lang" data-lang="ru">RU</button>' +
          '<button type="button" class="seg-btn' + (prefs.lang === 'en' ? ' active' : '') + '" data-action="set-lang" data-lang="en">EN</button>' +
        '</div></div>' +
    '</form></section>';
}

function settings() {
  return intro(
    escapeHTML(t('navSettings')),
    escapeHTML(t('settingsSub')),
    button('✦ ' + escapeHTML(t('wizardBtn')), 'open-wizard', '', 'primary')
  ) +
  prefsCardHTML() +
  '<div class="grid-2 section-gap" id="settings-grid">' + settingsCardsHTML() + '</div>';
}

function wizardPlatformReady(key) {
  if (key === 'youtube_ru') return Boolean(platforms?.youtube_ru?.ready ?? data.google?.hasAccess);
  if (key === 'youtube_en') return Boolean(platforms?.youtube_en?.ready);
  if (key === 'vk') return Boolean(platforms?.vk?.ready ?? vkMeta?.connected);
  if (key === 'tiktok') return Boolean(platforms?.tiktok?.ready ?? data.tiktok?.account);
  return false;
}

function wizardStepHTML(stepKey) {
  const g = data.google || {};
  const tk = data.tiktok || {};
  const en = platforms?.youtube_en;
  const redirect = location.origin + '/oauth/tiktok';
  const ready = stepKey !== 'done' && wizardPlatformReady(stepKey);
  const readyBanner = ready ? '<div class="wiz-ready-note">✓ ' + escapeHTML(t('wizReadyNote')) + '</div>' : '';

  if (stepKey === 'youtube_ru') {
    return readyBanner +
      '<form class="fields" id="wiz-google-form">' +
        '<label class="field">YouTube Channel ID<input name="target" required pattern="UC[A-Za-z0-9_-]{22}" value="' + escapeHTML(g.target || '') + '" placeholder="UC…"></label>' +
        '<label class="field">OAuth JSON (Desktop app)<input type="file" name="oauth" accept=".json,application/json"></label>' +
        '<label class="field">API Key (optional)<input name="apiKey" type="password" autocomplete="off" placeholder="' + (g.hasKey ? 'Сохранено' : 'Необязательно') + '"></label>' +
        '<div class="actions"><button class="button primary">' + escapeHTML(t('saveBtn')) + '</button>' +
          '<button class="button" type="button" data-wiz-action="google-connect"' + (g.hasOAuth ? '' : ' disabled') + '>Войти через Google</button></div>' +
      '</form>';
  }
  if (stepKey === 'vk') {
    return readyBanner +
      '<form class="fields" id="wiz-vk-form">' +
        '<label class="field">ID сообщества (без минуса)<input name="group_id" required pattern="[0-9]+" value="' + escapeHTML(vkMeta.account?.group_id || '') + '" placeholder=""></label>' +
        '<label class="field">Access Token (video, groups)<input name="token" type="password" required autocomplete="off" placeholder="vk1.a.…"></label>' +
        '<details><summary class="hint">Автообновление VK ID (необязательно)</summary><div class="fields section-gap">' +
          '<label class="field">Refresh Token<input name="refresh_token" type="password" autocomplete="off"></label>' +
          '<label class="field">Device ID<input name="device_id" autocomplete="off"></label></div></details>' +
        '<div class="actions"><button class="button vk-btn">' + escapeHTML(t('saveBtn')) + ' VK</button></div>' +
        '<p class="hint">Строго <strong>wallpost=0</strong> — без публикаций на личную стену.</p>' +
      '</form>';
  }
  if (stepKey === 'youtube_en') {
    return readyBanner +
      '<form class="fields" id="wiz-yt-en-form">' +
        '<p class="hint">' + escapeHTML(en?.ready ? en.detail : t('wizEnPickFile')) + '</p>' +
        '<label class="field">' + escapeHTML(t('wizEnPickFile')) + '<input type="file" name="token_file" accept=".json,application/json"></label>' +
        '<details><summary class="hint">' + escapeHTML(t('wizEnPathDetails')) + '</summary><div class="section-gap">' +
          '<label class="field">Путь к JSON<input name="token_path" placeholder="C:\\path\\to\\youtube_en_token.json"></label></div></details>' +
        '<div class="actions"><button class="button primary">Импортировать</button></div>' +
      '</form>';
  }
  if (stepKey === 'tiktok') {
    return readyBanner +
      '<form class="fields" id="wiz-tiktok-form">' +
        '<label class="field">Client key<input name="key" type="password" required autocomplete="off" placeholder="' + (tk.configured ? 'Сохранено' : '') + '"></label>' +
        '<label class="field">Client secret<input name="secret" type="password" required autocomplete="off"></label>' +
        '<div class="field"><span>Redirect URI</span><div class="copy-row"><code>' + escapeHTML(redirect) + '</code>' +
          '<button type="button" class="button small" data-wiz-action="copy-uri" data-text="' + escapeHTML(redirect) + '">Копировать</button></div></div>' +
        '<div class="actions"><button class="button primary">' + escapeHTML(t('saveBtn')) + '</button>' +
          '<button type="button" class="button" data-wiz-action="tiktok-connect"' + (tk.configured ? '' : ' disabled') + '>Войти через TikTok</button></div>' +
      '</form>';
  }
  const doneCount = TARGET_ORDER.filter(wizardPlatformReady).length;
  return '<p class="muted">' + escapeHTML(t('wizSummarySub', {done: doneCount})) + '</p>' +
    '<div class="wiz-summary-grid">' +
      TARGET_ORDER.map(key => {
        const ok = wizardPlatformReady(key);
        return '<div class="wiz-sum-card"><div class="plat-card-title"><span class="p-icon ' + key + '">' + PLATFORMS[key].icon + '</span><strong>' + PLATFORMS[key].label + '</strong></div>' +
          '<span class="status ' + (ok ? 'good' : 'warn') + '">' + escapeHTML(ok ? t('connected') : t('needsSetup')) + '</span></div>';
      }).join('') +
    '</div>' +
    '<div class="actions">' +
      '<button type="button" class="button" data-wiz-action="check-all">⟳ ' + escapeHTML(t('wizCheckAll')) + '</button>' +
      '<button type="button" class="button" data-wiz-action="to-drafts">' + escapeHTML(t('wizToDrafts')) + '</button>' +
    '</div>';
}

function renderWizard() {
  if (!wizardDialog) return;
  const stepKey = WIZ_STEPS[wizardStep] || 'youtube_ru';
  const stepper = WIZ_STEPS.map((key, idx) => {
    const label = key === 'done' ? t('wizStepDone') : PLATFORMS[key].short;
    const ok = key === 'done' ? TARGET_ORDER.every(wizardPlatformReady) : wizardPlatformReady(key);
    return '<button type="button" class="wiz-step' + (idx === wizardStep ? ' active' : '') + (ok ? ' ok' : '') +
      '" data-wiz-step="' + idx + '"><i></i>' + escapeHTML(label) + '</button>';
  }).join('');
  const title = stepKey === 'done' ? t('wizSummaryTitle') : PLATFORMS[stepKey].label;
  wizardDialog.innerHTML =
    '<div class="wiz-head"><div><h2>' + escapeHTML(t('wizTitle')) + '</h2><p>' + escapeHTML(t('wizSub')) + '</p></div>' +
      '<button type="button" class="wiz-close" data-wiz-action="close" aria-label="Close">×</button></div>' +
    '<div class="wiz-stepper">' + stepper + '</div>' +
    '<div class="wiz-body"><div class="panel-head"><h3>' + escapeHTML(title) + '</h3></div>' + wizardStepHTML(stepKey) + '</div>' +
    '<div class="wiz-foot">' +
      '<div class="actions">' +
        (wizardStep > 0 ? '<button type="button" class="button secondary" data-wiz-action="prev">' + escapeHTML(t('wizBack')) + '</button>' : '') +
      '</div>' +
      '<div class="actions">' +
        (wizardStep < WIZ_STEPS.length - 1
          ? '<button type="button" class="button secondary" data-wiz-action="next">' + escapeHTML(t('wizSkip')) + '</button>' +
            '<button type="button" class="button primary" data-wiz-action="next">' + escapeHTML(t('wizNext')) + '</button>'
          : '<button type="button" class="button primary" data-wiz-action="finish">' + escapeHTML(t('wizFinish')) + '</button>') +
      '</div>' +
    '</div>';
}

function openWizard(step = 0) {
  wizardStep = Math.max(0, Math.min(WIZ_STEPS.length - 1, step));
  renderWizard();
  if (!wizardDialog.open) wizardDialog.showModal();
}

function mskDateKey(ms) {
  return new Date(ms + 10800000).toISOString().slice(0, 10);
}

function mskTimeHHMM(ms) {
  return new Date(ms + 10800000).toISOString().slice(11, 16);
}

function mskTodayKey() {
  return mskDateKey(Date.now());
}

function keyToUTC(key) {
  const [y, m, d] = key.split('-').map(Number);
  return Date.UTC(y, m - 1, d);
}

function addDaysKey(key, delta) {
  return new Date(keyToUTC(key) + delta * 86400000).toISOString().slice(0, 10);
}

function weekStartKey(key) {
  const dow = new Date(keyToUTC(key)).getUTCDay(); // 0=Sun..6=Sat
  const shift = dow === 0 ? -6 : 1 - dow;
  return addDaysKey(key, shift);
}

function slotBucketForHHMM(hhmm) {
  const [h, m] = hhmm.split(':').map(Number);
  const mins = h * 60 + m;
  let best = null;
  let bestDiff = Infinity;
  for (const slot of CAL_SLOTS) {
    const [sh, sm] = slot.split(':').map(Number);
    const diff = Math.abs(mins - (sh * 60 + sm));
    if (diff <= 75 && diff < bestDiff) {
      best = slot;
      bestDiff = diff;
    }
  }
  return best || 'other';
}

function calendarEvents() {
  const events = [];
  for (const job of data.jobs) {
    const target = job.target || 'youtube_ru';
    if (calFilterPlatform !== 'all' && target !== calFilterPlatform) continue;
    const raw = job.schedule || job.published;
    if (!raw) continue;
    const ms = Date.parse(raw);
    if (!Number.isFinite(ms)) continue;
    events.push({
      job,
      target,
      ms,
      dayKey: mskDateKey(ms),
      hhmm: mskTimeHHMM(ms),
      slot: slotBucketForHHMM(mskTimeHHMM(ms)),
      isPlanned: Boolean(job.schedule && job.state !== 'uploaded' && job.state !== 'archive'),
      conflict: false,
    });
  }
  events.sort((a, b) => a.ms - b.ms);
  // Same-platform conflicts: only flag active/upcoming scheduled items within 45 min
  const nowMs = Date.now();
  const byTargetDay = new Map();
  for (const ev of events) {
    const isActiveOrUpcoming = ['draft', 'retryable', 'sending'].includes(ev.job.state) || (ev.job.schedule && ev.ms >= nowMs);
    if (!isActiveOrUpcoming) continue;
    const k = ev.target + '|' + ev.dayKey;
    if (!byTargetDay.has(k)) byTargetDay.set(k, []);
    byTargetDay.get(k).push(ev);
  }
  for (const group of byTargetDay.values()) {
    for (let i = 1; i < group.length; i++) {
      if (group[i].ms - group[i - 1].ms < 45 * 60000) {
        group[i - 1].conflict = true;
        group[i].conflict = true;
      }
    }
  }
  return events;
}

function calEventHTML(ev) {
  const j = ev.job;
  const cls = 'cal-event ' + ev.target + (ev.isPlanned ? '' : ' uploaded') + (ev.conflict ? ' conflict' : '');
  const title = escapeHTML(j.title || '(без названия)');
  const act = j.state === 'draft'
    ? (ev.target === 'tiktok' ? 'data-action="open-tt" data-id="' + j.id + '"' : 'data-action="edit" data-id="' + j.id + '"')
    : (jobURL(j) ? 'data-action="open-url" data-url="' + escapeHTML(jobURL(j)) + '"' : 'data-action="edit-readonly"');
  return '<button type="button" class="' + cls + '" ' + act + ' title="' + title + ' · ' + ev.hhmm + ' МСК">' +
    '<span class="cal-event-top"><span class="cal-event-time">' + pBadge(ev.target) + ' ' + escapeHTML(ev.hhmm) + '</span>' +
    (ev.conflict ? '<span class="cal-conflict-tag">⚠</span>' : (j.state === 'draft' ? '<span class="cal-event-time">черн.</span>' : '')) +
    '</span><span class="cal-event-title">' + title + '</span></button>';
}

function calendarPage() {
  const today = mskTodayKey();
  const events = calendarEvents();
  const byDay = new Map();
  for (const ev of events) {
    if (!byDay.has(ev.dayKey)) byDay.set(ev.dayKey, []);
    byDay.get(ev.dayKey).push(ev);
  }

  let days = [];
  let periodLabel = '';
  let monthPrefix = '';
  if (calView === 'week') {
    const start = addDaysKey(weekStartKey(today), calOffset * 7);
    for (let i = 0; i < 7; i++) days.push(addDaysKey(start, i));
    periodLabel = calShortFmt.format(new Date(keyToUTC(days[0]))) + ' — ' + calShortFmt.format(new Date(keyToUTC(days[6])));
  } else {
    const [ty, tm] = today.split('-').map(Number);
    const first = new Date(Date.UTC(ty, tm - 1 + calOffset, 1));
    monthPrefix = first.toISOString().slice(0, 7);
    periodLabel = calMonthFmt.format(first);
    periodLabel = periodLabel.charAt(0).toUpperCase() + periodLabel.slice(1);
    const start = weekStartKey(first.toISOString().slice(0, 10));
    const last = new Date(Date.UTC(first.getUTCFullYear(), first.getUTCMonth() + 1, 0));
    const endKey = last.toISOString().slice(0, 10);
    const totalDays = Math.ceil(((keyToUTC(endKey) - keyToUTC(start)) / 86400000 + 1) / 7) * 7;
    for (let i = 0; i < Math.max(35, totalDays); i++) days.push(addDaysKey(start, i));
  }

  const inPeriodSet = new Set(calView === 'week' ? days : days.filter(d => d.startsWith(monthPrefix)));
  const periodEvents = events.filter(ev => inPeriodSet.has(ev.dayKey));
  const scheduledCount = periodEvents.filter(ev => ev.isPlanned || Boolean(ev.job.schedule)).length;
  const conflictCount = periodEvents.filter(ev => ev.conflict).length;

  let emptySlotsCount = 0;
  for (const d of inPeriodSet) {
    if (d < today) continue;
    const dayEvs = byDay.get(d) || [];
    for (const slot of CAL_SLOTS) {
      if (!dayEvs.some(e => e.slot === slot)) emptySlotsCount++;
    }
  }

  const unscheduled = data.jobs.filter(j =>
    j.state === 'draft' && !j.schedule &&
    (calFilterPlatform === 'all' || (j.target || 'youtube_ru') === calFilterPlatform)
  );

  let gridHTML = '';
  if (calView === 'week') {
    const headerRow = '<div class="cal-corner">МСК</div>' + days.map((d, i) => {
      const cls = 'cal-day-head' + (d === today ? ' today' : (d < today ? ' past' : ''));
      const num = calShortFmt.format(new Date(keyToUTC(d)));
      return '<div class="' + cls + '"><small>' + CAL_WEEKDAYS[i] + '</small><strong>' + escapeHTML(num) + '</strong></div>';
    }).join('');
    const rowsHTML = [...CAL_SLOTS, 'other'].map(slot => {
      const label = slot === 'other'
        ? '<div class="cal-slot-label">Другое<small>вне слотов</small></div>'
        : '<div class="cal-slot-label">' + slot + '<small>МСК</small></div>';
      const cells = days.map(d => {
        const dayEvs = (byDay.get(d) || []).filter(e => e.slot === slot);
        const hasConflict = dayEvs.some(e => e.conflict);
        const isPast = d < today;
        const isEmpty = !dayEvs.length;
        const dtVal = slot === 'other' ? d + 'T18:00' : d + 'T' + slot;
        const cls = 'cal-cell' +
          (isEmpty && !isPast && slot !== 'other' ? ' empty' : '') +
          (isPast ? ' past' : '') +
          (hasConflict ? ' conflict' : '') +
          (d === today ? ' today-col' : '');
        if (isEmpty) {
          return '<div class="' + cls + '">' +
            (isPast ? '' : '<button type="button" class="cal-add-btn" data-action="cal-new" data-datetime="' + dtVal + '">＋ Добавить</button>') +
          '</div>';
        }
        return '<div class="' + cls + '">' + dayEvs.map(calEventHTML).join('') +
          (!isPast ? '<button type="button" class="cal-add-inline" data-action="cal-new" data-datetime="' + dtVal + '">＋ слот</button>' : '') +
        '</div>';
      }).join('');
      return label + cells;
    }).join('');
    gridHTML = '<div class="cal-week-grid">' + headerRow + rowsHTML + '</div>';
  } else {
    const heads = '<div class="cal-month-head-row">' + CAL_WEEKDAYS.map(w => '<div class="cal-weekday">' + w + '</div>').join('') + '</div>';
    const cells = days.map(d => {
      const dayEvs = byDay.get(d) || [];
      const inMonth = d.startsWith(monthPrefix);
      const isPast = d < today;
      const hasConflict = dayEvs.some(e => e.conflict);
      const firstEmpty = CAL_SLOTS.find(s => !dayEvs.some(e => e.slot === s)) || '12:00';
      const dtVal = d + 'T' + firstEmpty;
      const cls = 'cal-month-cell' +
        (!inMonth ? ' outside' : '') +
        (d === today ? ' today' : '') +
        (inMonth && !isPast && !dayEvs.length ? ' empty-day' : '') +
        (hasConflict ? ' conflict' : '');
      const dayNum = Number(d.slice(8, 10));
      const visible = dayEvs.slice(0, 4);
      const more = dayEvs.length - visible.length;
      return '<div class="' + cls + '">' +
        '<div class="cal-month-top"><span class="cal-day-num">' + dayNum + '</span>' +
          (hasConflict ? '<span class="cal-conflict-tag">⚠ Конфликт</span>' : '') +
          (inMonth && !isPast ? '<button type="button" class="cal-add-inline" data-action="cal-new" data-datetime="' + dtVal + '" title="Создать ролик на ' + d + '">＋</button>' : '') +
        '</div>' +
        visible.map(calEventHTML).join('') +
        (more > 0 ? '<div class="cal-more">ещё +' + more + '</div>' : '') +
        (inMonth && !isPast && !dayEvs.length ? '<button type="button" class="cal-add-btn" data-action="cal-new" data-datetime="' + dtVal + '">Пустой день · ＋</button>' : '') +
      '</div>';
    }).join('');
    gridHTML = heads + '<div class="cal-month-grid">' + cells + '</div>';
  }

  return intro(
    escapeHTML(t('navCalendar')),
    escapeHTML(t('calSub')),
    button(escapeHTML(t('newVideoBtn')), 'new', '', 'primary')
  ) +
  '<div class="grid grid-4">' +
    '<div class="metric"><span class="muted">В периоде (план)</span><b>' + fmt(scheduledCount) + '</b></div>' +
    '<div class="metric"><span class="muted">Пустых окон вперёд</span><b>' + fmt(emptySlotsCount) + '</b></div>' +
    '<div class="metric"><span class="muted">Конфликтов</span><b>' + fmt(conflictCount) + '</b></div>' +
    '<div class="metric"><span class="muted">Без даты (черновики)</span><b>' + fmt(unscheduled.length) + '</b></div>' +
  '</div>' +
  '<section class="panel section-gap">' +
    '<div class="cal-toolbar">' +
      '<div class="pill-row">' +
        '<button type="button" class="filter-pill ' + (calView === 'week' ? 'active' : '') + '" data-cal-view="week">Неделя</button>' +
        '<button type="button" class="filter-pill ' + (calView === 'month' ? 'active' : '') + '" data-cal-view="month">Месяц</button>' +
      '</div>' +
      '<div class="cal-nav">' +
        button('←', 'cal-prev') +
        '<span class="cal-period-label">' + escapeHTML(periodLabel) + '</span>' +
        button('→', 'cal-next') +
        button('Сегодня', 'cal-today') +
      '</div>' +
      '<div class="pill-row">' +
        [['all', 'Все'], ...TARGET_ORDER.map(k => [k, pMeta(k).short])].map(([key, label]) =>
          '<button type="button" class="filter-pill ' + (calFilterPlatform === key ? 'active' : '') +
          '" data-cal-platform="' + key + '">' + escapeHTML(label) + '</button>'
        ).join('') +
      '</div>' +
    '</div>' +
    '<div class="cal-legend section-gap">' +
      TARGET_ORDER.map(k => '<span class="cal-legend-item">' + pBadge(k) + escapeHTML(pMeta(k).label) + '</span>').join('') +
      '<span class="cal-legend-item"><i class="cal-legend-swatch"></i>пустой слот</span>' +
      '<span class="cal-legend-item"><i class="cal-legend-swatch conflict"></i>конфликт (одна площадка &lt; 45 мин)</span>' +
    '</div>' +
    '<div class="cal-grid-wrap">' + gridHTML + '</div>' +
  '</section>' +
  (unscheduled.length
    ? '<section class="panel section-gap"><div class="panel-head"><h2>Черновики без расписания</h2><span class="muted">' + unscheduled.length + ' шт.</span></div>' +
      '<div class="cal-unscheduled">' + jobsHTML(unscheduled.slice(0, 12), 'drafts') + '</div></section>'
    : '');
}

function deltaBadgeHTML(val, suffix = '') {
  if (val == null) return '<div class="stats-delta flat">нет пред. среза</div>';
  if (val === 0) return '<div class="stats-delta flat">0' + suffix + '</div>';
  const cls = val > 0 ? 'up' : 'down';
  const sign = val > 0 ? '+' : '';
  return '<div class="stats-delta ' + cls + '">' + sign + fmt(val) + suffix + '</div>';
}

function statsPage() {
  return intro(
    escapeHTML(t('navStats')),
    escapeHTML(t('statsSub')),
    button(escapeHTML(t('statsRefreshBtn')), 'stats-refresh', '', 'primary')
  ) +
  '<div class="stats-toolbar">' +
    '<div class="pill-row">' +
      '<button type="button" class="filter-pill ' + (statsDays === 7 ? 'active' : '') + '" data-stats-days="7">' + escapeHTML(t('statsDays7')) + '</button>' +
      '<button type="button" class="filter-pill ' + (statsDays === 30 ? 'active' : '') + '" data-stats-days="30">' + escapeHTML(t('statsDays30')) + '</button>' +
    '</div>' +
    '<div class="pill-row">' +
      [['all', t('filterAll')], ...TARGET_ORDER.map(k => [k, pMeta(k).short])].map(([key, label]) =>
        '<button type="button" class="filter-pill ' + (statsPlatform === key ? 'active' : '') +
        '" data-stats-platform="' + key + '">' + escapeHTML(label) + '</button>'
      ).join('') +
    '</div>' +
  '</div>' +
  '<div id="stats-body" class="section-gap"><p class="muted" role="status">' + escapeHTML(t('statsLoading')) + '</p></div>';
}

function statsRankListHTML(rows, emptyText) {
  if (!rows?.length) return '<p class="empty">' + escapeHTML(emptyText) + '</p>';
  return '<div class="stats-rank-list">' + rows.map((r, i) => {
    const safe = safeRemoteUrl(r.url);
    const titleEl = safe
      ? '<a class="stats-rank-title" target="_blank" rel="noopener" href="' + escapeHTML(safe) + '">' + escapeHTML(r.title || t('statsUntitled')) + ' ↗</a>'
      : '<span class="stats-rank-title">' + escapeHTML(r.title || t('statsUntitled')) + '</span>';
    const meta = (r.published ? r.published : '—') +
      (r.stay_pct != null ? ' · Stay ' + fmt(r.stay_pct) + '%' : '') +
      ' · ' + fmt(r.likes) + t('statsLikesShort');
    return '<div class="stats-rank-row">' +
      '<span>' + pBadge(r.platform) + '</span>' +
      '<div class="stats-rank-title"><strong>' + (i + 1) + '.</strong> ' + titleEl + '<span class="stats-rank-meta">' + escapeHTML(meta) + '</span></div>' +
      '<div class="stats-rank-num">' + fmt(r.views) + '<span class="stats-rank-meta">' + escapeHTML(t('viewsShort')) + '</span></div>' +
    '</div>';
  }).join('') + '</div>';
}

function renderStatsBody(res) {
  const box = document.querySelector('#stats-body');
  if (!box) return;
  if (!res?.available) {
    box.innerHTML = '<section class="panel"><div class="empty-box"><strong>Срезы аналитики ещё не собраны</strong>' +
      escapeHTML(res?.message || 'Нажмите «Обновить срез» сверху, чтобы собрать данные по 4 площадкам.') + '</div></section>';
    return;
  }
  const t = res.totals || {};
  const ar = res.avg_retention || {};
  const platCards = TARGET_ORDER.map(key => {
    const p = res.platforms?.[key] || {};
    const d = p.delta;
    const subCount = key === 'vk' ? p.members_count : p.subscribers;
    const subLabel = key === 'vk' ? 'участн.' : (key === 'tiktok' ? '' : 'подп.');
    return '<div class="stats-plat-card ' + key + '">' +
      '<div class="stats-plat-head"><span class="stats-plat-title">' + pBadge(key) + escapeHTML(pMeta(key).label) + '</span>' +
        '<span class="stats-plat-sub">' + escapeHTML(p.handle || '') + '</span></div>' +
      '<div><div class="stats-plat-big">' + fmt(p.views) + '</div>' +
        '<span class="stats-plat-sub">просмотров за ' + res.days + ' дн.</span>' +
        deltaBadgeHTML(d?.views) + '</div>' +
      '<div class="stats-plat-row">' +
        '<span>Роликов: <b>' + fmt(p.videos_count) + '</b></span>' +
        '<span>Лайки: <b>' + fmt(p.likes) + '</b> (' + fmt(p.like_rate_pct) + '%)</span>' +
        (p.stay_pct != null ? '<span>Stay: <b>' + fmt(p.stay_pct) + '%</b></span>' : '') +
        (subCount != null && subLabel ? '<span>' + subLabel + ': <b>' + fmt(subCount) + '</b></span>' : '') +
      '</div></div>';
  }).join('');

  const retPoints = [
    ['Stay%', ar.stay_pct, true],
    ['@3s', ar.s3, false],
    ['@6s', ar.s6, false],
    ['@12s', ar.s12, false],
    ['@18s', ar.s18, false],
    ['@24s', ar.s24, false],
  ].map(([lbl, val, isStay]) => {
    const clamped = val == null ? 0 : Math.max(0, Math.min(100, Number(val)));
    return '<div class="ret-point"><small>' + lbl + '</small>' +
      '<strong>' + (val == null ? '—' : fmt(val) + '%') + '</strong>' +
      '<progress class="ret-meter' + (isStay ? ' stay' : '') + '" max="100" value="' + clamped + '"></progress></div>';
  }).join('');

  const retRows = (res.retention_videos || []).map(v => {
    const safe = safeRemoteUrl(v.url);
    const title = safe
      ? '<a target="_blank" rel="noopener" href="' + escapeHTML(safe) + '">' + escapeHTML(v.title) + ' ↗</a>'
      : escapeHTML(v.title);
    const bar = val => {
      if (val == null) return '—';
      const cl = Math.max(0, Math.min(100, Number(val)));
      return '<div class="stats-ret-bar-cell"><progress class="ret-meter stay" max="100" value="' + cl + '"></progress><span>' + fmt(val) + '%</span></div>';
    };
    return [
      title,
      fmt(v.views),
      bar(v.stay_pct),
      v.s3 == null ? '—' : fmt(v.s3) + '%',
      v.s6 == null ? '—' : fmt(v.s6) + '%',
      v.s12 == null ? '—' : fmt(v.s12) + '%',
    ];
  });

  const snapNote = 'Срез: ' + escapeHTML(res.snapshot_date || '—') +
    (res.previous_date ? ' · дельты к ' + escapeHTML(res.previous_date) : ' · нет предыдущего среза для дельт');
  const errKeys = Object.keys(res.errors || {});
  const errBanner = errKeys.length
    ? '<div class="pf-item warn">⚠ Ошибки источников в срезе: ' + escapeHTML(errKeys.join(', ')) + '</div>'
    : '';

  box.innerHTML =
    '<p class="hint">' + snapNote + '</p>' +
    errBanner +
    '<div class="grid grid-4 section-gap">' +
      '<div class="metric"><span class="muted">Просмотры (' + res.days + ' дн.)</span><b>' + fmt(t.views) + '</b>' + deltaBadgeHTML(t.views_delta) + '</div>' +
      '<div class="metric"><span class="muted">Лайки (' + fmt(t.like_rate_pct) + '%)</span><b>' + fmt(t.likes) + '</b>' + deltaBadgeHTML(t.likes_delta) + '</div>' +
      '<div class="metric"><span class="muted">Комментарии</span><b>' + fmt(t.comments) + '</b></div>' +
      '<div class="metric"><span class="muted">Роликов в окне</span><b>' + fmt(t.videos_count) + '</b></div>' +
    '</div>' +
    '<div class="grid grid-4 section-gap">' + platCards + '</div>' +
    '<div class="stats-rank-grid section-gap">' +
      '<section class="panel"><div class="panel-head"><h2>Топ-5 роликов</h2><span class="muted">по просмотрам</span></div>' +
        statsRankListHTML(res.top5, 'Нет роликов за выбранный период.') + '</section>' +
      '<section class="panel"><div class="panel-head"><h2>Антитоп-5</h2><span class="muted">требуют разбора хука</span></div>' +
        statsRankListHTML(res.antitop5, 'Недостаточно данных для антитопа.') + '</section>' +
    '</div>' +
    '<section class="panel section-gap"><div class="panel-head"><h2>Кривая удержания Shorts (YouTube RU)</h2>' +
      '<span class="muted">' + (ar.count ? 'Среднее по ' + ar.count + ' роликам' : 'Нет данных удержания') + '</span></div>' +
      '<div class="ret-curve-grid">' + retPoints + '</div>' +
      (retRows.length
        ? '<div class="section-gap">' + table(['Ролик', 'Просм.', 'Stay%', '@3s', '@6s', '@12s'], retRows) + '</div>'
        : '<p class="empty section-gap">За этот период нет Shorts с данными удержания.</p>') +
    '</section>';
}

async function fillStats() {
  const box = document.querySelector('#stats-body');
  if (!box) return;
  try {
    statsData = await request('/api/stats?days=' + encodeURIComponent(statsDays) + '&platform=' + encodeURIComponent(statsPlatform));
    renderStatsBody(statsData);
  } catch (error) {
    box.innerHTML = notice(error.message);
  }
}

const sections = {overview, ideas, drafts, calendar: calendarPage, stats: statsPage, analytics, vk: vkPage, tiktok, settings};

async function render() {
  const prev = active;
  const section = location.hash.slice(1);
  active = allowed.has(section) ? section : 'overview';
  document.querySelector('#topbar-section').textContent = sectionTitle(active);
  document.querySelectorAll('nav a').forEach(link => {
    if (link.hash === '#' + active) link.setAttribute('aria-current', 'page');
    else link.removeAttribute('aria-current');
  });
  page.innerHTML = sections[active]();
  if (prev !== active) window.scrollTo(0, 0);
  if (active === 'ideas') await fillIdeas();
  if (active === 'stats') await fillStats();
  if (active === 'vk') syncVKPreview();
  if (active === 'tiktok') await fillTikTok();
}

function confirmModal({title, lines, confirmText = 'Подтвердить', danger = false}) {
  const btn = document.querySelector('#dialog-confirm');
  btn.textContent = confirmText;
  btn.className = 'button ' + (danger ? 'danger' : 'primary');
  document.querySelector('#dialog-content').innerHTML =
    '<div class="panel-head"><h2>' + escapeHTML(title) + '</h2></div>' +
    lines.map(line => '<p class="muted">' + line + '</p>').join('');
  dialog.returnValue = 'cancel';
  dialog.showModal();
  return new Promise(resolve => dialog.addEventListener('close', () => resolve(dialog.returnValue === 'approve'), {once: true}));
}

function approve(job) {
  const target = job.target || 'youtube_ru';
  const p = pMeta(target);
  const extra = target === 'vk'
    ? 'Сообщество: <strong>' + escapeHTML(vkMeta.account?.name || 'VK') + '</strong> · строго <strong>wallpost=0</strong> (без личной стены)'
    : target === 'youtube_en'
      ? 'Канал: <strong>' + escapeHTML(platforms?.youtube_en?.detail || 'YouTube EN') + '</strong>'
      : 'Канал: <strong>' + escapeHTML(data.google.channel?.name || 'YouTube') + '</strong> · ' +
        (job.audience ? 'Для детей' : 'Общая аудитория') + ' · ' +
        (job.notify ? 'с уведомлением' : 'без уведомления');
  return confirmModal({
    title: 'Подтвердите публикацию',
    confirmText: 'Опубликовать · ' + p.short,
    lines: [
      pBadge(target) + ' <strong>' + escapeHTML(job.title) + '</strong>',
      'Видимость: <strong>' + escapeHTML(dest[job.privacy]) + '</strong> · ' +
        (job.schedule ? stamp(job.schedule) + ' МСК' : 'выпуск сразу'),
      extra,
    ],
  });
}

async function withBusy(control, task) {
  if (control) control.disabled = true;
  try { await task(); }
  catch (error) { alertUser(error.message, true); }
  finally { if (control) control.disabled = false; }
}

function jsonReport(result) {
  const container = document.querySelector('#analysis-result');
  if (!container) return;
  container.innerHTML = '<div class="section-gap">' + table(result.columns.map(name => columns[name] || name),
    result.rows.map(row => row.map((value, i) => typeof value === 'number' ?
      fmt(['elapsedVideoTimeRatio','audienceWatchRatio'].includes(result.columns[i]) ? value * 100 : value) : escapeHTML(value)))) + '</div>';
  const column = result.columns.includes('day') ? 'views' : 'audienceWatchRatio';
  const i = result.columns.indexOf(column);
  if (!result.rows.length || i < 0) return;
  const chart = document.createElement('div');
  chart.className = 'chart';
  chart.setAttribute('aria-hidden', 'true');
  const maximum = Math.max(1, ...result.rows.map(row => row[i] || 0));
  for (const row of result.rows) {
    const bar = document.createElement('div');
    bar.style.height = 100 * (row[i] || 0) / maximum + '%';
    bar.title = String(row[0]) + ' · ' + fmt(row[i]);
    chart.append(bar);
  }
  container.prepend(chart);
}

const submissions = {
  'trend-form': async form => {
    const target = document.querySelector('#trend-result');
    target.innerHTML = notice('Запрашиваем выдачу YouTube…');
    try { target.innerHTML = trendTable((await request('/api/trends?' + new URLSearchParams(new FormData(form)))).rows); }
    catch (error) { target.innerHTML = notice(error.message); }
  },
  'draft-form': async form => {
    const values = new FormData(form);
    const job = data.jobs.find(row => row.id === editing);
    const rawTags = String(values.get('tags') || '').split(',').map(s => s.trim()).filter(Boolean);
    const selectedList = job ? [String(values.get('target') || job.target || 'youtube_ru')] : selectedTargetsOrdered();
    const isMulti = !job && selectedList.length > 1;
    const primaryTarget = selectedList[0];
    const videoFile = values.get('video');
    const coverFile = values.get('cover');
    if (isMulti && !videoFile?.size) {
      throw new Error('Для кросс-поста прикрепите файл MP4.');
    }
    const payload = {
      title: values.get('title'),
      description: values.get('description'),
      version: job?.version,
      target: primaryTarget,
      privacy: values.get('privacy'),
      schedule: values.get('schedule') ? values.get('schedule') + ':00+03:00' : null,
      audience: values.has('audience'),
      notify: values.has('notify'),
      tags: rawTags.length ? rawTags : null,
    };
    const saved = await request('/api/drafts' + (job ? '/' + job.id : ''), 'POST', payload);
    editing = saved.id;
    calPrefillSchedule = null;
    draftTarget = primaryTarget;
    draftTargets = new Set([primaryTarget]);
    draftPreflight = null;
    draftCrosspostResult = null;
    let cpRes = null;
    try {
      for (const [kind, file] of [['video', videoFile], ['cover', coverFile]]) {
        if (file?.size) await request('/api/drafts/' + saved.id + '/' + kind, 'POST', file);
      }
      if (isMulti) {
        const cleanOverrides = {};
        for (const t of selectedList.slice(1)) {
          const ov = draftOverrides[t];
          if (!ov) continue;
          const entry = {};
          if (ov.title && ov.title.trim()) entry.title = ov.title.trim();
          if (ov.description && ov.description.trim()) entry.description = ov.description.trim();
          if (ov.schedule && ov.schedule.trim()) entry.schedule = ov.schedule.trim() + ':00+03:00';
          if (Object.keys(entry).length) cleanOverrides[t] = entry;
        }
        cpRes = await request('/api/drafts/' + saved.id + '/crosspost', 'POST', {
          targets: selectedList.slice(1),
          schedule_mode: draftScheduleMode,
          stagger_minutes: Number(draftStaggerMinutes),
          copy_cover: Boolean(draftCopyCover),
          overrides: cleanOverrides,
        });
        draftCrosspostResult = cpRes;
        draftOverrides = {};
      }
    } finally { await reload(); await render(); }
    if (cpRes) {
      const hasWarn = (cpRes.warnings || []).length > 0;
      alertUser('Создано черновиков: ' + (1 + cpRes.created.length) + (hasWarn ? ' — есть предупреждения, проверьте карточку ниже.' : '.'), hasWarn);
    } else {
      alertUser('Черновик сохранён.');
    }
  },
  'analytics-form': async form => {
    const values = new URLSearchParams(new FormData(form));
    if (values.has('retention')) values.set('retention', 'true');
    const container = document.querySelector('#analysis-result');
    container.innerHTML = notice('Получаем отчёт…');
    try { jsonReport(await request('/api/analytics?' + values)); }
    catch (error) { container.innerHTML = notice(error.message); }
  },
  'tt-csv': async form => {
    const values = new FormData(form);
    const file = values.get('csv');
    if (!file?.size || file.size > 2000000) throw new Error('Выберите CSV до 2 МБ.');
    const checked = values.get('checked') ? values.get('checked') + ':00+03:00' : null;
    const result = await request('/api/tiktok/import', 'POST', {csv: await file.text(), checked});
    await fillTikTok();
    form.reset();
    alertUser('Импортировано строк: ' + result.count);
  },
  'google-settings': async form => {
    const values = new FormData(form);
    const file = values.get('oauth');
    const clientId = values.get('clientId').trim();
    const clientSecret = values.get('clientSecret').trim();
    if (!file?.size && Boolean(clientId) !== Boolean(clientSecret)) {
      throw new Error('Укажите оба значения OAuth-клиента Google.');
    }
    let oauth = null;
    if (file?.size) oauth = JSON.parse(await file.text());
    else if (clientId) oauth = {installed: {client_id: clientId, client_secret: clientSecret}};
    await request('/api/google/settings', 'POST', {target: values.get('target'), apiKey: values.get('apiKey'), oauth});
    await reload(); await refreshPlatforms(); await render();
    alertUser('Настройки YouTube RU сохранены.');
  },
  'vk-settings': async form => {
    const values = Object.fromEntries(new FormData(form));
    await request('/api/platforms/vk', 'POST', {
      group_id: Number(values.group_id),
      token: values.token,
      refresh_token: values.refresh_token || undefined,
      device_id: values.device_id || undefined,
    });
    await refreshPlatforms();
    await render();
    alertUser('VK Видео подключён и проверен.');
  },
  'yt-en-settings': async form => {
    const values = new FormData(form);
    const file = values.get('token_file');
    const path = String(values.get('token_path') || '').trim();
    const payload = file?.size
      ? {token_json: JSON.parse(await file.text())}
      : {token_path: path};
    if (!file?.size && !path) throw new Error('Выберите JSON-файл токена или укажите путь к нему.');
    await request('/api/platforms/youtube-en/import', 'POST', payload);
    await refreshPlatforms();
    await render();
    alertUser('Токен YouTube EN импортирован.');
  },
  'prefs-form': async form => {
    const values = new FormData(form);
    await savePreferences({profile_name: String(values.get('profile_name') || '').trim()});
    alertUser(t('prefsSaved'));
  },
  'tiktok-settings': async form => {
    await request('/api/tiktok/settings', 'POST', Object.fromEntries(new FormData(form)));
    await reload(); await refreshPlatforms(); await render();
    alertUser('Настройки TikTok сохранены.');
  },
  'tt-post-form': async form => {
    const jobId = form.querySelector('#tt-job').value;
    const out = document.querySelector('#tt-post-result');
    const payload = {
      mode: 'direct',
      approve: true,
      title: form.querySelector('#tt-caption').value,
      privacy_level: form.querySelector('#tt-privacy').value,
      disable_comment: !form.querySelector('#tt-allow-comment').checked,
      disable_duet: !form.querySelector('#tt-allow-duet').checked,
      disable_stitch: !form.querySelector('#tt-allow-stitch').checked,
      commercial_disclosure: form.querySelector('#tt-disclosure').checked,
      brand_organic: form.querySelector('#tt-brand-organic').checked,
      brand_content: form.querySelector('#tt-brand-content').checked,
      music_confirmed: form.querySelector('#tt-music').checked,
    };
    const res = await request('/api/drafts/' + encodeURIComponent(jobId) + '/tiktok-post', 'POST', payload);
    if (out) {
      out.innerHTML = '<p class="line-note good">Отправлено в TikTok! Статус: <strong>' + escapeHTML(res.result?.remote_state || 'processing') +
        '</strong>. Обработка и появление в профиле обычно занимают несколько минут.</p>';
    }
    await reload();
    alertUser('Видео отправлено в TikTok (идёт обработка).');
  },
};

const actions = {
  new: async () => {
    editing = null;
    calPrefillSchedule = null;
    draftPreflight = null;
    draftCrosspostResult = null;
    draftOverrides = {};
    draftTargets = new Set([draftTarget || 'youtube_ru']);
    if (active !== 'drafts') location.hash = 'drafts';
    else await render();
    document.querySelector('#draft-title')?.focus();
  },
  'cal-new': async element => {
    editing = null;
    draftPreflight = null;
    draftCrosspostResult = null;
    draftOverrides = {};
    calPrefillSchedule = element.dataset.datetime || null;
    const t = calFilterPlatform !== 'all' ? calFilterPlatform : 'youtube_ru';
    draftTarget = t;
    draftTargets = new Set([t]);
    location.hash = 'drafts';
    setTimeout(() => document.querySelector('#draft-title')?.focus(), 60);
  },
  'cal-prev': async () => { calOffset -= 1; await render(); },
  'cal-next': async () => { calOffset += 1; await render(); },
  'cal-today': async () => { calOffset = 0; await render(); },
  'stats-refresh': async () => {
    const box = document.querySelector('#stats-body');
    if (box) box.innerHTML = '<p class="muted" role="status">Собираем свежий срез по 4 площадкам (YouTube RU/EN, VK, TikTok)…</p>';
    statsData = await request('/api/stats/refresh', 'POST', {days: statsDays, platform: statsPlatform});
    renderStatsBody(statsData);
    alertUser('Срез аналитики обновлён (' + (statsData.snapshot_date || '') + ').');
  },
  'open-url': async element => {
    const safe = safeRemoteUrl(element.dataset.url);
    if (safe) window.open(safe, '_blank', 'noopener');
  },
  'edit-readonly': async () => {
    alertUser('Этот ролик уже опубликован или отправлен — редактирование недоступно.');
  },
  'new-for': async element => {
    editing = null;
    calPrefillSchedule = null;
    draftPreflight = null;
    draftCrosspostResult = null;
    draftOverrides = {};
    draftTarget = element.dataset.target || 'youtube_ru';
    draftTargets = new Set([draftTarget]);
    location.hash = 'drafts';
  },
  'idea-to-draft': async element => {
    editing = null;
    calPrefillSchedule = null;
    draftPreflight = null;
    draftCrosspostResult = null;
    draftOverrides = {};
    draftTarget = 'youtube_ru';
    draftTargets = new Set(['youtube_ru']);
    location.hash = 'drafts';
    setTimeout(() => {
      const inp = document.querySelector('#draft-title');
      if (inp) { inp.value = (element.dataset.title || '').slice(0, 100); inp.focus(); }
    }, 60);
  },
  edit: async element => {
    editing = element.dataset.id;
    calPrefillSchedule = null;
    draftPreflight = null;
    draftCrosspostResult = null;
    if (active !== 'drafts') location.hash = 'drafts';
    else await render();
    document.querySelector('#draft-title')?.focus();
  },
  'open-crosspost': async element => {
    const job = data.jobs.find(row => row.id === element.dataset.id);
    if (!job) return;
    if (!job.video) throw new Error('Сначала прикрепите MP4 к черновику.');
    const srcTarget = job.target || 'youtube_ru';
    const others = TARGET_ORDER.filter(k => k !== srcTarget);
    const bodyHTML =
      '<h2>Кросс-пост черновика</h2>' +
      '<p class="muted">' + escapeHTML(job.title) + ' (' + escapeHTML(pMeta(srcTarget).label) + ')</p>' +
      '<div class="cp-modal-targets">' +
        others.map(k =>
          '<label class="cp-modal-opt selected"><input type="checkbox" name="cp_target" value="' + k + '" checked>' +
          pBadge(k) + '<span>' + escapeHTML(pMeta(k).label) + '</span></label>'
        ).join('') +
      '</div>' +
      '<div class="cp-mode-row">' +
        '<label class="cp-mode-pill' + (draftScheduleMode === 'same' ? ' active' : '') + '">' +
          '<input type="radio" name="cp_mode" value="same"' + (draftScheduleMode === 'same' ? ' checked' : '') + '>В одно время</label>' +
        '<label class="cp-mode-pill' + (draftScheduleMode === 'stagger' ? ' active' : '') + '">' +
          '<input type="radio" name="cp_mode" value="stagger"' + (draftScheduleMode === 'stagger' ? ' checked' : '') + '>Со сдвигом</label>' +
        '<select id="cp-modal-stagger" class="cp-stagger-select"' + (draftScheduleMode === 'same' ? ' disabled' : '') + '>' +
          [15, 30, 60, 120].map(m => '<option value="' + m + '"' + (draftStaggerMinutes === m ? ' selected' : '') + '>+' + m + ' мин</option>').join('') +
        '</select>' +
      '</div>' +
      '<label class="checkbox section-gap"><input type="checkbox" id="cp-modal-cover"' + (draftCopyCover ? ' checked' : '') + '>Копировать обложку (можно заменить отдельно в каждом черновике)</label>' +
      '<p class="hint section-gap">Для TikTok черновик всегда создаётся с auto=0 — публикация подтверждается вручную во вкладке «TikTok».</p>';
    document.querySelector('#dialog-content').innerHTML = bodyHTML;
    const confirmBtn = document.querySelector('#dialog-confirm');
    confirmBtn.textContent = 'Создать черновики';
    confirmBtn.className = 'button primary';
    dialog.showModal();
    const ok = await new Promise(resolve => {
      dialog.addEventListener('close', () => resolve(dialog.returnValue === 'approve'), {once: true});
    });
    if (!ok) return;
    const picked = [...dialog.querySelectorAll('input[name="cp_target"]:checked')].map(el => el.value);
    if (!picked.length) throw new Error('Выберите хотя бы одну площадку.');
    const mode = dialog.querySelector('input[name="cp_mode"]:checked')?.value || 'stagger';
    const step = Number(dialog.querySelector('#cp-modal-stagger')?.value || 15);
    const copyCover = Boolean(dialog.querySelector('#cp-modal-cover')?.checked);
    const res = await request('/api/drafts/' + encodeURIComponent(job.id) + '/crosspost', 'POST', {
      targets: picked,
      schedule_mode: mode,
      stagger_minutes: step,
      copy_cover: copyCover,
    });
    editing = job.id;
    draftCrosspostResult = res;
    draftScheduleMode = mode;
    draftStaggerMinutes = step;
    draftCopyCover = copyCover;
    await reload();
    if (active !== 'drafts') location.hash = 'drafts';
    else await render();
    const hasWarn = (res.warnings || []).length > 0;
    alertUser('Создано черновиков: ' + res.created.length + (hasWarn ? ' — проверьте предупреждения.' : '.'), hasWarn);
  },
  'open-tt': async element => {
    ttPreferredJobId = element.dataset.id;
    if (active !== 'tiktok') location.hash = 'tiktok';
    else await render();
  },
  preflight: async element => {
    const res = await request('/api/drafts/' + encodeURIComponent(element.dataset.id) + '/preflight');
    draftPreflight = res;
    const box = document.querySelector('#preflight-box');
    if (box) box.innerHTML = preflightHTML();
    alertUser(res.ok ? 'Проверка пройдена.' : 'Есть замечания — посмотрите список под кнопкой.', !res.ok);
  },
  'delete-draft': async element => {
    const job = data.jobs.find(row => row.id === element.dataset.id);
    if (!job) return;
    const ok = await confirmModal({
      title: 'Удалить черновик?',
      confirmText: 'Удалить',
      danger: true,
      lines: [
        '<strong>' + escapeHTML(job.title) + '</strong>',
        'Локальная запись и прикреплённые файлы MP4/обложки будут удалены из «Кадра». На площадки ничего не затрагивается.',
      ],
    });
    if (!ok) return;
    await request('/api/drafts/' + encodeURIComponent(job.id) + '/delete', 'POST', {});
    if (editing === job.id) editing = null;
    await reload(); await render();
    alertUser('Черновик удалён.');
  },
  upload: async element => {
    const job = data.jobs.find(row => row.id === element.dataset.id);
    if (!job) return;
    const target = job.target || 'youtube_ru';
    if (target === 'tiktok') {
      ttPreferredJobId = job.id;
      location.hash = 'tiktok';
      return;
    }
    if (target === 'youtube_ru' && !data.google.hasAccess) throw new Error('Подключите YouTube RU в разделе «Настройки».');
    if (target === 'vk' && !vkMeta.connected) throw new Error('Подключите VK Видео в разделе «Настройки».');
    if (target === 'youtube_en' && !platforms?.youtube_en?.ready) throw new Error('Подключите YouTube EN в разделе «Настройки».');
    if (await approve(job)) {
      const body = {approve: true, version: job.version};
      if (target === 'youtube_ru') body.channel = data.google.channel?.id;
      await request('/api/drafts/' + encodeURIComponent(job.id) + '/upload', 'POST', body);
      await reload(); await render();
      alertUser('Публикация началась (' + pMeta(target).label + ').');
    }
  },
  'vk-publish-selected': async () => {
    const id = document.querySelector('#vk-job')?.value;
    if (!id) throw new Error('Выберите черновик VK.');
    await actions.upload({dataset: {id}});
  },
  'vk-edit-selected': async () => {
    const id = document.querySelector('#vk-job')?.value;
    if (!id) return;
    editing = id;
    location.hash = 'drafts';
  },
  idea: async element => {
    const row = trendRows.get(element.dataset.id);
    const result = await request('/api/ideas', 'POST', row);
    await fillIdeas();
    alertUser(result.saved ? 'Видео сохранено в идеи.' : 'Видео уже есть в идеях.');
  },
  sync: async () => {
    await request('/api/youtube/sync', 'POST', {});
    await reload(); await refreshPlatforms(); await render();
    alertUser('Статусы и замеры обновлены.');
  },
  'tt-sync': async () => {
    const result = await request('/api/tiktok/sync', 'POST', {});
    await fillTikTok();
    alertUser('Замер сохранён · видео: ' + result.count);
  },
  channel: async () => {
    const {rows} = await request('/api/channel');
    document.querySelector('#channel-result').innerHTML = table(['Видео', 'Статус', 'Просмотры', 'Лайки'], rows.map(row => [
      '<a href="' + shortLink(row.id) + '" target="_blank" rel="noopener">' + escapeHTML(row.title) + '</a>',
      escapeHTML(dest[row.privacy] || '—'), fmt(row.views), fmt(row.likes)
    ]));
  },
  'tt-post-inbox': async () => {
    const jobId = document.querySelector('#tt-job')?.value;
    const music = document.querySelector('#tt-music')?.checked;
    const out = document.querySelector('#tt-post-result');
    if (!jobId || !music) throw new Error('Выберите видео и подтвердите TikTok Music Usage Confirmation.');
    const res = await request('/api/drafts/' + encodeURIComponent(jobId) + '/tiktok-post', 'POST', {
      mode: 'inbox', approve: true, music_confirmed: true,
    });
    if (out) {
      out.innerHTML = '<p class="line-note good">Загружено в черновики TikTok Inbox! Откройте приложение TikTok → Входящие, проверьте подпись и нажмите «Опубликовать» (' +
        escapeHTML(res.result?.publish_id || '') + ').</p>';
    }
    await reload();
    alertUser('Видео загружено в черновики TikTok Inbox.');
  },
  'copy-text': async element => {
    await navigator.clipboard.writeText(element.dataset.text || '');
    alertUser('Скопировано в буфер обмена.');
  },
  'google-connect': async () => { location.assign((await request('/api/google/connect', 'POST', {})).url); },
  'tiktok-connect': async () => { location.assign((await request('/api/tiktok/connect', 'POST', {})).url); },
  'open-wizard': async () => { openWizard(0); },
  'dismiss-onb': async () => {
    onbBannerDismissed = true;
    const slot = document.querySelector('#onboarding-banner-slot');
    if (slot) slot.innerHTML = '';
  },
  'set-theme': async element => {
    await savePreferences({theme: element.dataset.theme});
    await render();
  },
  'set-lang': async element => {
    await savePreferences({lang: element.dataset.lang});
    await render();
  },
  'pick-cover-frames': async element => {
    const id = element.dataset.id;
    const refresh = element.dataset.refresh === '1' ? '?refresh=1' : '';
    const slot = document.querySelector('#cover-frames-slot');
    if (slot) slot.innerHTML = '<div class="frame-picker"><p class="muted">' + escapeHTML(t('extractingFrames')) + '</p></div>';
    try {
      const res = await request('/api/drafts/' + encodeURIComponent(id) + '/cover-frames' + refresh);
      draftCoverFrames = res;
      draftCoverFramesFor = id;
      if (slot) slot.innerHTML = coverFramesHTML(id);
    } catch (err) {
      if (slot) slot.innerHTML = '<div class="frame-picker"><p class="hint">' + escapeHTML(err.message) + '</p></div>';
      throw err;
    }
  },
  'use-cover-frame': async element => {
    const id = element.dataset.id;
    const index = Number(element.dataset.index);
    await request('/api/drafts/' + encodeURIComponent(id) + '/cover-from-frame', 'POST', {index});
    await reload();
    await render();
    alertUser(t('coverUpdated'));
  },
  'close-cover-frames': async () => {
    draftCoverFrames = null;
    draftCoverFramesFor = null;
    const slot = document.querySelector('#cover-frames-slot');
    if (slot) slot.innerHTML = '';
  },
};

if (wizardDialog) {
  wizardDialog.addEventListener('click', event => {
    const stepBtn = event.target.closest('[data-wiz-step]');
    if (stepBtn) {
      wizardStep = Number(stepBtn.dataset.wizStep) || 0;
      renderWizard();
      return;
    }
    const act = event.target.closest('[data-wiz-action]');
    if (!act) return;
    const name = act.dataset.wizAction;
    if (name === 'close') wizardDialog.close();
    else if (name === 'prev') { wizardStep = Math.max(0, wizardStep - 1); renderWizard(); }
    else if (name === 'next') { wizardStep = Math.min(WIZ_STEPS.length - 1, wizardStep + 1); renderWizard(); }
    else if (name === 'finish') withBusy(act, async () => {
      await savePreferences({onboarding_done: true});
      wizardDialog.close();
      await render();
      alertUser(t('wizClosedSaved'));
    });
    else if (name === 'check-all') withBusy(act, async () => {
      await reload();
      await refreshPlatforms();
      renderWizard();
    });
    else if (name === 'to-drafts') withBusy(act, async () => {
      await savePreferences({onboarding_done: true});
      wizardDialog.close();
      editing = null;
      location.hash = '#drafts';
    });
    else if (name === 'copy-uri') withBusy(act, async () => {
      await navigator.clipboard.writeText(act.dataset.text || '');
      alertUser('Redirect URI скопирован.');
    });
    else if (name === 'google-connect') withBusy(act, async () => {
      location.assign((await request('/api/google/connect', 'POST', {})).url);
    });
    else if (name === 'tiktok-connect') withBusy(act, async () => {
      location.assign((await request('/api/tiktok/connect', 'POST', {})).url);
    });
  });
  wizardDialog.addEventListener('submit', event => {
    const id = event.target.id;
    const map = {
      'wiz-google-form': submissions['google-settings'],
      'wiz-vk-form': submissions['vk-settings'],
      'wiz-yt-en-form': submissions['yt-en-settings'],
      'wiz-tiktok-form': submissions['tiktok-settings'],
    };
    const fn = map[id];
    if (!fn) return;
    event.preventDefault();
    withBusy(event.submitter, async () => {
      await fn(event.target);
      renderWizard();
    });
  });
}

page.addEventListener('submit', event => {
  const handler = submissions[event.target.id];
  if (!handler) return;
  event.preventDefault();
  withBusy(event.submitter, () => handler(event.target));
});

page.addEventListener('change', event => {
  if (event.target.name === 'targets' && event.target.closest('#target-picker')) {
    const val = event.target.value;
    if (event.target.checked) {
      draftTargets.add(val);
    } else if (draftTargets.size > 1) {
      draftTargets.delete(val);
    } else {
      event.target.checked = true;
    }
    const ordered = selectedTargetsOrdered();
    draftTarget = ordered[0];
    document.querySelectorAll('#target-picker .target-opt').forEach(label => {
      label.classList.toggle('selected', label.querySelector('input').checked);
    });
    const hint = document.querySelector('#target-hint');
    if (hint) {
      hint.textContent = ordered.length > 1
        ? 'Режим кросс-постинга: один MP4 загрузится один раз и создаст отдельные черновики для выбранных площадок.'
        : draftsTargetHint(draftTarget);
    }
    const slot = document.querySelector('#crosspost-slot');
    if (slot) {
      const titleVal = document.querySelector('#draft-title')?.value || '';
      const descVal = document.querySelector('#draft-desc')?.value || '';
      const schedVal = document.querySelector('#draft-form input[name="schedule"]')?.value || '';
      slot.innerHTML = crosspostPanelHTML(titleVal, descVal, schedVal);
    }
    const submitBtn = document.querySelector('#draft-submit-btn');
    if (submitBtn) submitBtn.textContent = ordered.length > 1 ? 'Создать ' + ordered.length + ' черновиков' : 'Сохранить черновик';
    syncCrosspostLiveUI();
  }
  if (event.target.name === 'target' && event.target.closest('#target-picker')) {
    draftTarget = event.target.value;
    document.querySelectorAll('#target-picker .target-opt').forEach(label => {
      label.classList.toggle('selected', label.querySelector('input').checked);
    });
    const hint = document.querySelector('#target-hint');
    if (hint) hint.textContent = draftsTargetHint(draftTarget);
  }
  if (event.target.name === 'schedule_mode' && event.target.closest('#crosspost-panel')) {
    draftScheduleMode = event.target.value;
    document.querySelectorAll('#crosspost-panel .cp-mode-pill').forEach(label => {
      label.classList.toggle('active', label.querySelector('input').checked);
    });
    const sel = document.querySelector('#cp-stagger');
    if (sel) sel.disabled = draftScheduleMode === 'same';
    syncCrosspostLiveUI();
  }
  if (event.target.id === 'cp-stagger') {
    draftStaggerMinutes = Number(event.target.value) || 15;
    syncCrosspostLiveUI();
  }
  if (event.target.id === 'cp-copy-cover') {
    draftCopyCover = event.target.checked;
  }
  if (event.target.name === 'schedule' && event.target.closest('#draft-form')) {
    syncCrosspostLiveUI();
  }
  if (event.target.dataset.cpOverride && event.target.dataset.cpField === 'schedule') {
    const key = event.target.dataset.cpOverride;
    draftOverrides[key] = {...(draftOverrides[key] || {}), schedule: event.target.value};
    syncCrosspostLiveUI();
  }
  if (event.target.id === 'vk-job') syncVKPreview();
  if (event.target.closest('#tt-post-form')) {
    if (event.target.id === 'tt-job') {
      const cap = document.querySelector('#tt-caption');
      if (cap) delete cap.dataset.touched;
    }
    syncTikTokComposerUI();
  }
  if (event.target.closest('#settings-grid')) {
    document.querySelector('#settings-grid').dataset.dirty = '1';
  }
});

dialog.addEventListener('change', event => {
  if (event.target.name === 'cp_target') {
    event.target.closest('.cp-modal-opt')?.classList.toggle('selected', event.target.checked);
  }
  if (event.target.name === 'cp_mode') {
    dialog.querySelectorAll('.cp-mode-pill').forEach(label => {
      label.classList.toggle('active', label.querySelector('input').checked);
    });
    const sel = dialog.querySelector('#cp-modal-stagger');
    if (sel) sel.disabled = event.target.value === 'same';
  }
});

page.addEventListener('input', event => {
  if (event.target.id === 'draft-title') {
    const c = document.querySelector('#draft-title-count');
    if (c) c.textContent = event.target.value.length + ' / 100';
    syncCrosspostLiveUI();
  }
  if (event.target.id === 'draft-desc') {
    const c = document.querySelector('#draft-desc-count');
    if (c) c.textContent = event.target.value.length + ' симв.';
    syncCrosspostLiveUI();
  }
  if (event.target.dataset.cpOverride && event.target.dataset.cpField) {
    const key = event.target.dataset.cpOverride;
    const field = event.target.dataset.cpField;
    draftOverrides[key] = {...(draftOverrides[key] || {}), [field]: event.target.value};
    syncCrosspostLiveUI();
  }
  if (event.target.id === 'draft-search') {
    draftSearch = event.target.value;
    const list = document.querySelector('#job-list');
    if (list) list.innerHTML = jobsHTML(filteredDrafts(), 'drafts');
  }
  if (event.target.id === 'tt-caption') {
    event.target.dataset.touched = '1';
    syncTikTokComposerUI();
  }
  if (event.target.closest('#settings-grid')) {
    document.querySelector('#settings-grid').dataset.dirty = '1';
  }
});

page.addEventListener('click', event => {
  const sd = event.target.closest('[data-stats-days]');
  if (sd) {
    statsDays = Number(sd.dataset.statsDays) || 30;
    render().catch(error => alertUser(error.message, true));
    return;
  }
  const sp = event.target.closest('[data-stats-platform]');
  if (sp) {
    statsPlatform = sp.dataset.statsPlatform;
    render().catch(error => alertUser(error.message, true));
    return;
  }
  const cv = event.target.closest('[data-cal-view]');
  if (cv) {
    calView = cv.dataset.calView;
    calOffset = 0;
    render().catch(error => alertUser(error.message, true));
    return;
  }
  const cp = event.target.closest('[data-cal-platform]');
  if (cp) {
    calFilterPlatform = cp.dataset.calPlatform;
    render().catch(error => alertUser(error.message, true));
    return;
  }
  const pf = event.target.closest('[data-filter-platform]');
  if (pf) {
    draftFilterPlatform = pf.dataset.filterPlatform;
    document.querySelectorAll('[data-filter-platform]').forEach(el => el.classList.toggle('active', el === pf));
    const list = document.querySelector('#job-list');
    if (list) list.innerHTML = jobsHTML(filteredDrafts(), 'drafts');
    return;
  }
  const sf = event.target.closest('[data-filter-state]');
  if (sf) {
    draftFilterState = sf.dataset.filterState;
    document.querySelectorAll('[data-filter-state]').forEach(el => el.classList.toggle('active', el === sf));
    const list = document.querySelector('#job-list');
    if (list) list.innerHTML = jobsHTML(filteredDrafts(), 'drafts');
    return;
  }
  const element = event.target.closest('[data-action]');
  const handler = element && actions[element.dataset.action];
  if (handler) withBusy(element, () => handler(element));
});

page.addEventListener('dragover', event => {
  const zone = event.target.closest('#video-dropzone');
  if (zone) { event.preventDefault(); zone.classList.add('drag'); }
});
page.addEventListener('dragleave', event => {
  const zone = event.target.closest('#video-dropzone');
  if (zone && !zone.contains(event.relatedTarget)) zone.classList.remove('drag');
});
page.addEventListener('drop', event => {
  const zone = event.target.closest('#video-dropzone');
  if (!zone) return;
  event.preventDefault();
  zone.classList.remove('drag');
  const file = event.dataTransfer?.files?.[0];
  if (!file) return;
  const input = zone.querySelector(file.type.startsWith('image/') ? 'input[name="cover"]' : 'input[name="video"]');
  if (input) {
    const dt = new DataTransfer();
    dt.items.add(file);
    input.files = dt.files;
    alertUser('Файл прикреплён: ' + file.name + '. Нажмите «Сохранить черновик».');
  }
});

window.addEventListener('hashchange', () => render().catch(error => alertUser(error.message, true)));

setInterval(async () => {
  if (activePoll || !data.jobs.some(job => job.state === 'sending')) return;
  activePoll = true;
  try {
    await reload();
    if (active === 'drafts') {
      const list = document.querySelector('#job-list');
      if (list) list.innerHTML = jobsHTML(filteredDrafts(), 'drafts');
    } else if (active === 'vk' || active === 'overview') {
      await render();
    }
  } catch (error) { alertUser(error.message, true); }
  finally { activePoll = false; }
}, 3000);

Promise.all([reload(), loadPreferences()]).then(() => {
  render();
  refreshPlatforms();
}).catch(error => {
  page.innerHTML = intro('Кадр', escapeHTML(error.message), '<a href="/" class="button">Повторить</a>');
});
