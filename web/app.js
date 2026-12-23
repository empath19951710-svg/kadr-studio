'use strict';

const page = document.querySelector('#page');
const dialog = document.querySelector('#dialog');
const toast = document.querySelector('#toast');
const number = new Intl.NumberFormat('ru-RU', {maximumFractionDigits: 2});
const dateTime = new Intl.DateTimeFormat('ru-RU', {
  dateStyle: 'medium', timeStyle: 'short', timeZone: 'Europe/Moscow'
});
const allowed = new Set(['overview', 'ideas', 'drafts', 'analytics', 'tiktok', 'settings']);
const escapeHTML = value => String(value ?? '').replace(/[&<>"']/g, char => (
  {'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[char]
));
const shortLink = id => /^[A-Za-z0-9_-]{11}$/.test(id) ? 'https://youtu.be/' + id : '#';
const ttLink = url => /^https:\/\/www\.tiktok\.com\//.test(url || '') ? url : '';
const thumbURL = url => /^https:\/\/(?:[a-z0-9-]+\.)?ytimg\.com\//.test(url || '') ? url : '';
const fmt = value => value == null ? '—' : number.format(value);
const stamp = value => value ? dateTime.format(new Date(value)) : '—';
const button = (text, action, attrs = '') =>
  '<button class="button small" data-action="' + action + '" ' + attrs + '>' + text + '</button>';
const notice = text => '<p class="empty">' + escapeHTML(text) + '</p>';
const dest = {public: 'Открытый доступ', unlisted: 'Доступ по ссылке', private: 'Приватный доступ'};
const columns = {
  day: 'Дата (PT)', views: 'Просмотры', engagedViews: 'Вовлеч. просмотры',
  estimatedMinutesWatched: 'Минуты просмотра', subscribersGained: 'Подписки',
  averageViewDuration: 'Средняя длительность, с', averageViewPercentage: 'Средний просмотр, %',
  elapsedVideoTimeRatio: 'Позиция в видео, %', audienceWatchRatio: 'Доля просмотров, %',
  relativeRetentionPerformance: 'Относительное удержание'
};

let data = {google: {}, tiktok: {}, jobs: []};
let active = 'overview';
let editing = null;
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
  toastTimer = setTimeout(() => { toast.hidden = true; }, error ? 10000 : 4500);
}

async function reload() {
  data = await request('/api/overview');
  document.querySelector('#channel-name').textContent = data.google.channel?.name || 'ФизСпор';
  const connection = document.querySelector('#connection');
  connection.classList.toggle('online', Boolean(data.google.hasAccess));
  connection.replaceChildren(document.createElement('i'), document.createTextNode(
    data.google.hasAccess ? 'YouTube подключён' : 'Локальный режим'
  ));
}

function intro(title, subtitle, action = '') {
  return '<div class="intro"><div><h1>' + title + '</h1><p>' + subtitle + '</p></div>' + action + '</div>';
}

function state(job) {
  if (job.state === 'draft') return ['Черновик', ''];
  if (job.state === 'sending') return ['Передача ' + job.progress + '%', 'warn'];
  if (job.state === 'retryable') return ['Передача приостановлена', 'warn'];
  if (job.state === 'review') return ['Сверить в YouTube Studio', 'warn'];
  if (job.remote_state === 'failed' || job.remote_state === 'rejected') return ['Отклонён YouTube', 'warn'];
  if (job.remote_privacy === 'public' && job.remote_state === 'processed') return ['Опубликован', 'good'];
  if (job.schedule && job.remote_privacy === 'private' && Date.parse(job.schedule) > Date.now()) {
    return ['Запланирован', 'good'];
  }
  if (job.remote_state !== 'processed') return ['Обрабатывается', 'warn'];
  return [dest[job.remote_privacy] || 'Загружен', 'good'];
}

function jobsHTML(jobs, context = 'overview') {
  if (!jobs.length) return notice('Здесь появятся ролики из вашей рабочей папки.');
  return jobs.map(job => {
    const [label, tone] = state(job);
    const title = escapeHTML(job.title);
    const link = job.youtube_id
      ? '<a target="_blank" rel="noopener" href="' + shortLink(job.youtube_id) + '">' + title + '</a>' : title;
    const image = job.cover
      ? '<img class="job-thumb" src="/api/drafts/' + job.id + '/cover" alt="">'
      : '<div class="job-thumb" aria-hidden="true"></div>';
    let tail = '<span class="status ' + tone + '">' + label + '</span>';
    if (context === 'drafts') {
      if (job.state === 'draft') tail += button('Править', 'edit', 'data-id="' + job.id + '"');
      if ((job.state === 'draft' || job.state === 'retryable') && job.video) {
        tail += button(job.state === 'draft' ? 'К выпуску' : 'Продолжить', 'upload', 'data-id="' + job.id + '"');
      }
    } else if (job.latest?.views != null) {
      tail += '<b>' + fmt(job.latest.views) + ' <small class="muted">просм.</small></b>';
    }
    const date = job.published ? stamp(job.published) + ' МСК' :
      job.schedule ? stamp(job.schedule) + ' МСК' : job.video ? 'MP4 прикреплён' : 'Ожидает MP4';
    const problem = job.message ? '<p class="muted">' + escapeHTML(job.message) + '</p>' : '';
    return '<div class="job-row">' + image + '<div><h3>' + link + '</h3><p class="muted">' +
      date + '</p>' + problem + '</div><div class="right">' +
      (context === 'drafts' ? '<div class="actions">' + tail + '</div>' : tail) + '</div></div>';
  }).join('');
}

function overview() {
  const jobs = data.jobs;
  const published = jobs.filter(job => state(job)[0] === 'Опубликован');
  const measurements = published.filter(job => job.firstDay?.views != null);
  const counts = [
    ['Опубликовано в архиве', published.length],
    ['Готовится к выпуску', jobs.filter(job => ['draft', 'sending', 'retryable'].includes(job.state)).length],
    ['Срезов за первые сутки', measurements.length],
  ];
  const recent = [...jobs].sort((a, b) => String(b.published || b.updated).localeCompare(String(a.published || a.updated)));
  return intro('Обзор', 'От идеи до публикации и первого замера.', '<button class="button primary" data-action="new">＋ Новый черновик</button>') +
    '<div class="grid">' + counts.map(([label, count]) => '<div class="panel metric"><span>' + label +
      '</span><b>' + fmt(count) + '</b></div>').join('') + '</div>' +
    '<section class="panel section-gap"><div class="panel-head"><h2>Последние ролики</h2><a class="text-link" href="#drafts">Все ролики</a></div>' +
      jobsHTML(recent.slice(0, 7)) + '</section>' +
    '<div class="two section-gap"><section class="panel"><div class="panel-head"><h2>YouTube</h2></div><p class="muted">' +
      (data.google.hasAccess ? 'Данные канала, удержание и срезы просмотров.' : 'Подключите канал для получения данных и выпуска.') +
    '</p><p><a class="text-link" href="' + (data.google.hasAccess ? '#analytics' : '#settings') + '">Открыть YouTube →</a></p></section>' +
    '<section class="panel"><div class="panel-head"><h2>TikTok</h2></div><p class="muted">Метрики аккаунта и импорт CSV с удержанием.</p>' +
    '<p><a class="text-link" href="#tiktok">Открыть TikTok →</a></p></section></div>';
}

function ideas() {
  return intro('Поиск тем', 'Недавние короткие видео из выдачи YouTube.') +
    '<section class="panel"><form class="filters" id="trend-form"><label class="field">Тема<input name="q" value="физика бытовые опыты" maxlength="120" required></label>' +
    '<label class="field">Период<select name="days"><option value="7">7 дней</option><option value="14" selected>14 дней</option><option value="30">30 дней</option></select></label>' +
    '<label class="field">Язык<select name="lang"><option value="ru">Русский</option><option value="en">Английский</option></select></label>' +
    '<button class="button primary">Найти видео</button></form><p class="hint section-gap">Результаты упорядочены по общему числу просмотров. ' +
    'В подборке видео до трёх минут. YouTube может включать обычные короткие видео.</p><div id="trend-result"></div></section>' +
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
  container.innerHTML = rows.length ? rows.map(row => '<div class="job-row"><span aria-hidden="true">⌁</span>' +
    '<a href="' + shortLink(row.video_id) + '" target="_blank" rel="noopener">' + escapeHTML(row.title || row.video_id) + '</a>' +
    '<span class="muted">' + escapeHTML(row.channel) + '</span></div>').join('') : notice('Сохраните видео из выдачи для следующего выпуска.');
}

function moscowInput(value) {
  if (!value) return '';
  return new Date(Date.parse(value) + 10800000).toISOString().slice(0, 16);
}

function drafts() {
  const job = data.jobs.find(row => row.id === editing);
  const heading = job ? 'Редактировать черновик' : 'Новый черновик';
  return intro('Черновики', 'Локальные файлы и подготовка к выпуску на YouTube.') +
    '<section class="panel"><div class="panel-head"><h2>' + heading + '</h2>' +
    (job ? button('Новый черновик', 'new') : '') + '</div><form class="fields" id="draft-form">' +
    '<label class="field">Заголовок<input name="title" maxlength="100" required value="' + escapeHTML(job?.title) + '"></label>' +
    '<label class="field">Описание<textarea name="description" rows="3">' + escapeHTML(job?.description) + '</textarea></label>' +
    '<div class="two"><label class="field">Видео ' + (job?.video ? '· MP4 прикреплён' : '') + '<input type="file" name="video" accept="video/mp4,.mp4"></label>' +
    '<label class="field">Обложка ' + (job?.cover ? '· файл прикреплён' : '') + '<input type="file" name="cover" accept=".jpg,.jpeg,.png"></label></div>' +
    '<div class="two"><label class="field">Видимость<select name="privacy">' + Object.entries(dest).map(([key, name]) =>
      '<option value="' + key + '"' + ((job?.privacy || 'public') === key ? ' selected' : '') + '>' + name + '</option>'
    ).join('') + '</select></label><label class="field">Время выпуска · МСК <input type="datetime-local" name="schedule" value="' +
    escapeHTML(moscowInput(job?.schedule)) + '"></label></div><p class="hint">Пустое время означает выпуск сразу при отправке. YouTube может ограничить установку обложки для Shorts.</p>' +
    '<label class="checkbox"><input type="checkbox" name="audience"' + (job?.audience ? ' checked' : '') + '>Ролик предназначен для детей</label>' +
    '<label class="checkbox"><input type="checkbox" name="notify"' + ((job?.notify ?? 1) ? ' checked' : '') + '>Уведомить подписчиков</label>' +
    '<div class="actions"><button class="button primary">Сохранить черновик</button>' +
    (job?.video ? '<a class="button" download href="/api/drafts/' + job.id + '/download">Скачать MP4</a>' : '') + '</div></form></section>' +
    '<section class="panel"><div class="panel-head"><h2>Очередь и архив</h2>' + button('Обновить статус', 'sync') +
    '</div><div id="job-list">' + jobsHTML(data.jobs, 'drafts') + '</div></section>';
}

function analytics() {
  const end = new Date();
  const start = new Date(Date.now() - 13 * 86400000);
  return intro('YouTube', 'Метрики канала, удержание и первые сутки Shorts.', button('Обновить замеры', 'sync')) +
    '<section class="panel"><div class="panel-head"><h2>Первые 24 часа</h2></div>' + firstDayTable() + '</section>' +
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
  ])) + '<p class="hint section-gap">Студия снимает счётчики примерно каждые 4–5 минут, пока запущена. В таблицу попадает замер в пределах 5 минут от отметки суток. Метрики глубины просмотра доступны в отчётах YouTube за календарные дни.</p>';
}

const TT_PRIVACY_LABELS = {
  PUBLIC_TO_EVERYONE: 'Публично (Public to everyone)',
  MUTUAL_FOLLOW_FRIENDS: 'Друзья (Mutual followers)',
  FOLLOWER_OF_CREATOR: 'Подписчики (Followers only)',
  SELF_ONLY: 'Только я (Private / Only me)',
};
let ttCreatorInfo = null;

function tiktok() {
  const readyJobs = data.jobs.filter(j => j.video);
  const options = readyJobs.map(j => {
    const tag = j.target === 'tiktok' ? ' [TT]' : j.target === 'youtube_en' ? ' [EN]' : j.target === 'vk' ? ' [VK]' : ' [RU]';
    return '<option value="' + escapeHTML(j.id) + '">' + escapeHTML((j.title || j.id).slice(0, 72) + tag) + '</option>';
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
          '<label class="field">Подпись / заголовок (можно редактировать)<textarea id="tt-caption" name="title" rows="3" maxlength="2200" required></textarea>' +
            '<span class="hint" id="tt-char-count">0 / 2200</span></label>' +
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
    ) : '<p class="empty">В «Кадре» пока нет черновиков с прикреплённым MP4.</p>') +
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
      cap.value = (job.title || '').slice(0, 2200);
      if (cnt) cnt.textContent = cap.value.length + ' / 2200';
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
      // Strictly NO pre-selected default value per TikTok Content Sharing Guidelines!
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

function settings() {
  const g = data.google;
  const t = data.tiktok;
  return intro('Настройки', 'Подключение аккаунтов по официальным API.') +
    '<div class="two"><section class="panel"><div class="panel-head"><h2>YouTube / Google</h2><span class="status ' +
      (g.hasAccess ? 'good">Подключён' : '">Локальный режим') + '</span></div><form class="fields" id="google-settings">' +
      '<label class="field">Канал YouTube (ID)<input name="target" required pattern="UC[A-Za-z0-9_-]{22}" value="' + escapeHTML(g.target) + '"></label>' +
      '<label class="field">Ключ API для поиска<input name="apiKey" type="password" autocomplete="off" placeholder="' +
      (g.hasKey ? 'Ключ сохранён' : 'Можно использовать подключение Google') + '"></label>' +
      '<label class="field">OAuth JSON типа Desktop app<input type="file" name="oauth" accept=".json,application/json"></label>' +
      '<details><summary>Ввести данные OAuth вручную</summary><div class="fields section-gap">' +
      '<label class="field">OAuth Client ID<input name="clientId" autocomplete="off"></label>' +
      '<label class="field">OAuth Client Secret<input name="clientSecret" type="password" autocomplete="off"></label></div></details>' +
      '<div class="actions"><button class="button primary">Сохранить</button>' +
      '<button class="button" type="button" data-action="google-connect"' + (g.hasOAuth ? '' : ' disabled') + '>Войти через Google</button></div>' +
      '<p class="hint">Включите YouTube Data API v3 и YouTube Analytics API в <a target="_blank" rel="noopener" href="https://console.cloud.google.com/apis/dashboard">Google Cloud</a>.</p></form></section>' +
      '<section class="panel"><div class="panel-head"><h2>TikTok</h2><span class="status ' +
      (t.account ? 'good">' + escapeHTML(t.account.name || 'Подключён') : '">Ожидает подключения') + '</span></div>' +
      '<form class="fields" id="tiktok-settings"><label class="field">Client key<input name="key" type="password" required autocomplete="off" placeholder="' +
      (t.configured ? 'Ключ сохранён' : '') + '"></label><label class="field">Client secret<input name="secret" type="password" required autocomplete="off"></label>' +
      '<div class="actions"><button class="button primary">Сохранить</button><button type="button" class="button" data-action="tiktok-connect"' +
      (t.configured ? '' : ' disabled') + '>Войти через TikTok</button></div>' +
      '<p class="hint">В <a target="_blank" rel="noopener" href="https://developers.tiktok.com/">TikTok for Developers</a> включите Login Kit, Display API и Content Posting API. Добавьте адрес возврата ' +
      escapeHTML(location.origin) + '/oauth/tiktok и разрешения user.info.basic, video.list, video.upload, video.publish.</p></form></section></div>';
}

const sections = {overview, ideas, drafts, analytics, tiktok, settings};

async function render() {
  const section = location.hash.slice(1);
  active = allowed.has(section) ? section : 'overview';
  document.querySelectorAll('nav a').forEach(link => {
    if (link.hash === '#' + active) link.setAttribute('aria-current', 'page');
    else link.removeAttribute('aria-current');
  });
  page.innerHTML = sections[active]();
  if (active === 'ideas') await fillIdeas();
  if (active === 'tiktok') await fillTikTok();
}

function approve(job) {
  document.querySelector('#dialog-content').innerHTML = '<div class="panel-head"><h2>Подтвердите выпуск</h2></div>' +
    '<p><strong>' + escapeHTML(job.title) + '</strong></p><p class="muted">' +
    escapeHTML(data.google.channel?.name || 'YouTube') + ' · ' + escapeHTML(dest[job.privacy]) + ' · ' +
    (job.schedule ? stamp(job.schedule) + ' МСК' : 'сразу') + '</p><p class="muted">' +
    (job.audience ? 'Для детей' : 'Общая аудитория') + ' · ' +
    (job.notify ? 'с уведомлением подписчиков' : 'без уведомления подписчиков') + '</p>';
  dialog.returnValue = 'cancel';
  dialog.showModal();
  return new Promise(resolve => dialog.addEventListener('close', () => resolve(dialog.returnValue === 'approve'), {once: true}));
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
    const payload = {
      title: values.get('title'), description: values.get('description'), version: job?.version,
      privacy: values.get('privacy'), schedule: values.get('schedule') ? values.get('schedule') + ':00+03:00' : null,
      audience: values.has('audience'), notify: values.has('notify')
    };
    const saved = await request('/api/drafts' + (job ? '/' + job.id : ''), 'POST', payload);
    editing = saved.id;
    try {
      for (const kind of ['video', 'cover']) {
        const file = values.get(kind);
        if (file?.size) await request('/api/drafts/' + saved.id + '/' + kind, 'POST', file);
      }
    } finally { await reload(); await render(); }
    alertUser('Черновик сохранён.');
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
    if (file?.size) {
      oauth = JSON.parse(await file.text());
    } else if (clientId) {
      oauth = {installed: {client_id: clientId, client_secret: clientSecret}};
    }
    await request('/api/google/settings', 'POST', {target: values.get('target'), apiKey: values.get('apiKey'), oauth});
    await reload(); await render();
    alertUser('Настройки Google сохранены.');
  },
  'tiktok-settings': async form => {
    await request('/api/tiktok/settings', 'POST', Object.fromEntries(new FormData(form)));
    await reload(); await render();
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
      out.innerHTML = '<p class="line-note">Отправлено в TikTok! Статус: <strong>' + escapeHTML(res.result?.remote_state || 'processing') +
        '</strong>. Обработка и появление в профиле обычно занимают несколько минут.</p>';
    }
    await reload();
    alertUser('Видео отправлено в TikTok (идёт обработка).');
  },
};

const actions = {
  new: async () => {
    editing = null;
    if (active !== 'drafts') location.hash = 'drafts';
    else await render();
  },
  edit: async element => { editing = element.dataset.id; await render(); document.querySelector('#draft-form input')?.focus(); },
  upload: async element => {
    const job = data.jobs.find(row => row.id === element.dataset.id);
    if (!data.google.hasAccess) throw new Error('Подключите канал YouTube в настройках.');
    if (await approve(job)) {
      await request('/api/drafts/' + job.id + '/upload', 'POST',
        {approve: true, version: job.version, channel: data.google.channel?.id});
      await reload(); await render();
      alertUser('Передача началась.');
    }
  },
  idea: async element => {
    const row = trendRows.get(element.dataset.id);
    const result = await request('/api/ideas', 'POST', row);
    await fillIdeas();
    alertUser(result.saved ? 'Видео сохранено в идеи.' : 'Видео уже есть в идеях.');
  },
  sync: async () => {
    await request('/api/youtube/sync', 'POST', {});
    await reload(); await render();
    alertUser('Замеры YouTube обновлены.');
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
      mode: 'inbox',
      approve: true,
      music_confirmed: true,
    });
    if (out) {
      out.innerHTML = '<p class="line-note">Загружено в черновики TikTok Inbox! Откройте приложение TikTok → Входящие, проверьте подпись и нажмите «Опубликовать» (' +
        escapeHTML(res.result?.publish_id || '') + ').</p>';
    }
    await reload();
    alertUser('Видео загружено в черновики TikTok Inbox.');
  },
  'google-connect': async () => { location.assign((await request('/api/google/connect', 'POST', {})).url); },
  'tiktok-connect': async () => { location.assign((await request('/api/tiktok/connect', 'POST', {})).url); },
};

page.addEventListener('submit', event => {
  const handler = submissions[event.target.id];
  if (!handler) return;
  event.preventDefault();
  withBusy(event.submitter, () => handler(event.target));
});

page.addEventListener('change', event => {
  if (event.target.closest('#tt-post-form')) {
    if (event.target.id === 'tt-job') {
      const cap = document.querySelector('#tt-caption');
      if (cap) delete cap.dataset.touched;
    }
    syncTikTokComposerUI();
  }
});

page.addEventListener('input', event => {
  if (event.target.id === 'tt-caption') {
    event.target.dataset.touched = '1';
    syncTikTokComposerUI();
  }
});

page.addEventListener('click', event => {
  const element = event.target.closest('[data-action]');
  const handler = element && actions[element.dataset.action];
  if (handler) withBusy(element, () => handler(element));
});

window.addEventListener('hashchange', () => render().catch(error => alertUser(error.message, true)));
setInterval(async () => {
  if (activePoll || !data.jobs.some(job => job.state === 'sending')) return;
  activePoll = true;
  try {
    await reload();
    const list = document.querySelector('#job-list');
    if (list) list.innerHTML = jobsHTML(data.jobs, 'drafts');
    if (active === 'overview') await render();
  } catch (error) { alertUser(error.message, true); }
  finally { activePoll = false; }
}, 3500);

reload().then(render).catch(error => {
  page.innerHTML = intro('Кадр', escapeHTML(error.message), '<a href="/" class="button">Повторить</a>');
});
