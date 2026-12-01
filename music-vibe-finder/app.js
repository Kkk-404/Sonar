/* Сонар — онлайн-поиск похожих композиций по названию/исполнителю
   плюс локальное акустическое сравнение загруженных аудиофайлов. */
(() => {
  'use strict';

  const TARGET_RATE = 11025;
  const FFT_SIZE = 2048;
  const MAX_SPECTRAL_FRAMES = 300;
  const MAX_LIBRARY = 80;
  const MAX_FILE_SIZE = 120 * 1024 * 1024;
  const MEL_BANDS = 26;
  const MFCC_COUNT = 12;
  const $ = (id) => document.getElementById(id);

  // Appearance is entirely local: uploads are decoded and resized in the browser.
  function setupVinylSettings() {
    const settings = $('vinylSettings');
    const disc = document.querySelector('.art-disc');
    const input = $('vinylImage');
    const status = $('vinylStatus');
    const buttons = [...settings.querySelectorAll('[data-vinyl-style]')];
    const customButton = settings.querySelector('[data-vinyl-style="custom"]');
    const tabs = ['Records', 'Motion', 'Effects', 'Brand'].map((name) => $('vinylTab' + name));
    const showTab = (tab, focus = false) => {
      tabs.forEach((item) => {
        const active = item === tab;
        item.setAttribute('aria-selected', String(active));
        item.tabIndex = active ? 0 : -1;
        $(item.getAttribute('aria-controls')).hidden = !active;
      });
      if (focus) tab.focus();
    };
    tabs.forEach((tab, index) => {
      tab.addEventListener('click', () => showTab(tab));
      tab.addEventListener('keydown', (event) => {
        let next;
        if (event.key === 'ArrowRight') next = (index + 1) % tabs.length;
        else if (event.key === 'ArrowLeft') next = (index + tabs.length - 1) % tabs.length;
        else if (event.key === 'Home') next = 0;
        else if (event.key === 'End') next = tabs.length - 1;
        else return;
        event.preventDefault(); showTab(tabs[next], true);
      });
    });
    let customImage = '';
    const read = (key) => { try { return localStorage.getItem(key) || ''; } catch { return ''; } };
    const write = (key, value) => { try { localStorage.setItem(key, value); return true; } catch { return false; } };
    const speedInput = $('vinylSpeed');
    const speedValue = $('vinylSpeedValue');
    const pauseButton = $('vinylPause');
    const quickPause = $('vinylQuickPause');
    const directionButton = $('vinylDirection');
    const brand = disc.querySelector('.vinyl-brand');
    const favoriteButton = $('vinylFavorite');
    const filterButton = $('vinylFilter');
    const randomOnOpen = $('vinylRandomOnOpen');
    let paused = read('sonar-vinyl-paused') === '1';
    let filterFavorites = false;
    let favorites = [];
    try { const stored = JSON.parse(read('sonar-vinyl-favorites') || '[]'); if (Array.isArray(stored)) favorites = stored.filter((v) => typeof v === 'string'); } catch { /* Ignore damaged settings. */ }
    const applySpeed = (rpm, persist = false) => {
      rpm = Math.round(Math.min(78, Math.max(0, rpm)) * 10) / 10;
      speedInput.value = String(rpm);
      const label = rpm === 0 ? 'Остановлена' : `${String(rpm).replace('.', ',')} об/мин`;
      speedValue.textContent = label;
      speedInput.setAttribute('aria-valuetext', label);
      if (rpm > 0) {
        // Preserve the current animation phase while changing its duration.
        const animation = typeof disc.getAnimations === 'function' ? disc.getAnimations().find((item) => item.animationName === 'vinyl-turn') : null;
        const oldDuration = animation?.effect?.getComputedTiming().duration;
        const oldTime = animation?.currentTime;
        const duration = 60 / rpm;
        disc.style.setProperty('--vinyl-duration', `${duration}s`);
        if (animation && typeof oldDuration === 'number' && oldDuration > 1 && typeof oldTime === 'number') {
          // getAnimations forces the style update before the new currentTime is set.
          disc.getAnimations();
          animation.currentTime = oldTime / oldDuration * duration * 1000;
        }
      }
      const stopped = paused || rpm === 0;
      disc.style.setProperty('--vinyl-play-state', stopped ? 'paused' : 'running');
      pauseButton.setAttribute('aria-pressed', String(stopped));
      quickPause.setAttribute('aria-pressed', String(stopped));
      pauseButton.textContent = stopped ? '▶ Продолжить' : '⏸ Пауза';
      quickPause.textContent = stopped ? '▶' : '⏸';
      quickPause.setAttribute('aria-label', stopped ? 'Продолжить вращение пластинки' : 'Остановить вращение пластинки');
      if (persist && !write('sonar-vinyl-speed', String(rpm))) status.textContent = 'Скорость изменена, но браузер не разрешил сохранить её.';
    };
    const savedSpeed = read('sonar-vinyl-speed');
    const parsedSpeed = Number(savedSpeed);
    applySpeed(savedSpeed !== '' && Number.isFinite(parsedSpeed) && parsedSpeed >= 0 && parsedSpeed <= 78 ? parsedSpeed : 15);
    speedInput.addEventListener('input', () => { status.textContent = ''; applySpeed(Number(speedInput.value), true); });
    const togglePause = () => {
      const stopped = paused || Number(speedInput.value) === 0;
      paused = !stopped;
      write('sonar-vinyl-paused', paused ? '1' : '0');
      applySpeed(stopped && Number(speedInput.value) === 0 ? 15 : Number(speedInput.value), stopped && Number(speedInput.value) === 0);
    };
    pauseButton.addEventListener('click', togglePause);
    quickPause.addEventListener('click', togglePause);
    const setDirection = (reverse, save = false) => {
      disc.style.setProperty('--vinyl-direction', reverse ? 'reverse' : 'normal');
      directionButton.textContent = reverse ? '↺ Против часовой' : '↻ По часовой';
      directionButton.setAttribute('aria-pressed', String(reverse));
      if (save) write('sonar-vinyl-reverse', reverse ? '1' : '0');
    };
    setDirection(read('sonar-vinyl-reverse') === '1');
    directionButton.addEventListener('click', () => setDirection(directionButton.getAttribute('aria-pressed') !== 'true', true));
    const effect = $('vinylEffect');
    effect.value = ['sheen', 'glow', 'hologram', 'stardust', 'gold', 'beam', 'off'].includes(read('sonar-vinyl-effect')) ? read('sonar-vinyl-effect') : 'sheen';
    disc.dataset.effect = effect.value;
    effect.addEventListener('change', () => { disc.dataset.effect = effect.value; write('sonar-vinyl-effect', effect.value); });
    const visible = $('vinylBrandVisible');
    const size = $('vinylBrandSize');
    const position = $('vinylBrandPosition');
    visible.checked = read('sonar-vinyl-brand-visible') !== '0';
    const savedSize = Number(read('sonar-vinyl-brand-size'));
    size.value = savedSize >= 9 && savedSize <= 22 ? String(savedSize) : '13';
    position.value = ['top', 'center', 'bottom'].includes(read('sonar-vinyl-brand-position')) ? read('sonar-vinyl-brand-position') : 'bottom';
    const applyBrand = () => {
      brand.hidden = !visible.checked;
      disc.style.setProperty('--vinyl-brand-size', `${size.value}px`);
      $('vinylBrandSizeValue').textContent = `${size.value} px`;
      disc.style.setProperty('--vinyl-brand-top', position.value === 'top' ? '12%' : position.value === 'center' ? '50%' : 'auto');
      disc.style.setProperty('--vinyl-brand-bottom', position.value === 'bottom' ? '12%' : 'auto');
      disc.style.setProperty('--vinyl-brand-translate', position.value === 'center' ? '-50%' : '0');
    };
    applyBrand();
    visible.addEventListener('change', () => { applyBrand(); write('sonar-vinyl-brand-visible', visible.checked ? '1' : '0'); });
    size.addEventListener('input', () => { applyBrand(); write('sonar-vinyl-brand-size', size.value); });
    position.addEventListener('change', () => { applyBrand(); write('sonar-vinyl-brand-position', position.value); });
    const showCustom = () => {
      customButton.hidden = !customImage;
      if (customImage) {
        disc.style.setProperty('--custom-vinyl-image', `url("${customImage}")`);
        customButton.querySelector('.vinyl-swatch').style.backgroundImage = `url("${customImage}")`;
      }
    };
    const refreshFavorites = () => {
      const isFavorite = favorites.includes(disc.dataset.style);
      favoriteButton.setAttribute('aria-pressed', String(isFavorite));
      favoriteButton.textContent = isFavorite ? '★ В избранном' : '☆ В избранное';
      filterButton.setAttribute('aria-pressed', String(filterFavorites));
      filterButton.textContent = '★ Только избранные';
      buttons.forEach((button) => {
        const style = button.dataset.vinylStyle;
        button.hidden = (style === 'custom' && !customImage) || (filterFavorites && !favorites.includes(style));
        const original = button.dataset.title || button.querySelector('span + span').firstChild.textContent;
        button.dataset.title = original;
        button.querySelector('span + span').firstChild.textContent = `${favorites.includes(style) ? '★ ' : ''}${original}`;
      });
    };
    const select = (style, persist = true) => {
      if (!buttons.some((button) => button.dataset.vinylStyle === style) || (style === 'custom' && !customImage)) style = 'photo-01';
      disc.dataset.style = style;
      buttons.forEach((button) => button.setAttribute('aria-pressed', String(button.dataset.vinylStyle === style)));
      refreshFavorites();
      if (persist && !write('sonar-vinyl-style', style)) status.textContent = 'Стиль применён, но браузер не разрешил сохранить его.';
    };
    customImage = read('sonar-vinyl-image');
    // Only images produced by our canvas are restored, never arbitrary CSS or external URLs.
    if (!/^data:image\/(png|webp|jpeg);base64,[A-Za-z0-9+/=]+$/.test(customImage)) customImage = '';
    showCustom();
    const randomStyle = () => {
      const choices = buttons.filter((button) => button.dataset.vinylStyle !== 'custom' || customImage).map((button) => button.dataset.vinylStyle);
      const alternatives = choices.filter((style) => style !== disc.dataset.style);
      const pool = alternatives.length ? alternatives : choices;
      select(pool[Math.floor(Math.random() * pool.length)]);
    };
    randomOnOpen.checked = read('sonar-vinyl-random-open') === '1';
    select(read('sonar-vinyl-style') || 'photo-01', false);
    if (randomOnOpen.checked) randomStyle();
    randomOnOpen.addEventListener('change', () => write('sonar-vinyl-random-open', randomOnOpen.checked ? '1' : '0'));
    $('vinylRandom').addEventListener('click', () => { if (filterFavorites) { filterFavorites = false; } randomStyle(); });
    favoriteButton.addEventListener('click', () => {
      const style = disc.dataset.style;
      favorites = favorites.includes(style) ? favorites.filter((item) => item !== style) : [...favorites, style];
      if (!write('sonar-vinyl-favorites', JSON.stringify(favorites))) status.textContent = 'Избранное изменено, но не сохранилось в браузере.';
      refreshFavorites();
    });
    filterButton.addEventListener('click', () => { filterFavorites = !filterFavorites; refreshFavorites(); status.textContent = filterFavorites && !favorites.length ? 'Избранного пока нет. Выбери пластинку и нажми «В избранное».' : ''; });
    buttons.forEach((button) => button.addEventListener('click', () => {
      status.textContent = '';
      select(button.dataset.vinylStyle);
    }));
    const crop = $('vinylCrop');
    const cropCanvas = $('vinylCropPreview');
    const cropZoom = $('vinylCropZoom');
    const cropX = $('vinylCropX');
    const cropY = $('vinylCropY');
    let cropImage = null;
    let loadSequence = 0;
    const drawCrop = (canvas) => {
      const side = Math.min(cropImage.naturalWidth, cropImage.naturalHeight) / Number(cropZoom.value);
      const x = (cropImage.naturalWidth - side) * Number(cropX.value) / 100;
      const y = (cropImage.naturalHeight - side) * Number(cropY.value) / 100;
      const context = canvas.getContext('2d');
      context.clearRect(0, 0, canvas.width, canvas.height);
      context.drawImage(cropImage, x, y, side, side, 0, 0, canvas.width, canvas.height);
    };
    [cropZoom, cropX, cropY].forEach((control) => control.addEventListener('input', () => { if (cropImage) drawCrop(cropCanvas); }));
    let drag = null;
    cropCanvas.addEventListener('pointerdown', (event) => {
      if (!cropImage || (event.pointerType === 'mouse' && event.button !== 0)) return;
      const side = Math.min(cropImage.naturalWidth, cropImage.naturalHeight) / Number(cropZoom.value);
      const rect = cropCanvas.getBoundingClientRect();
      drag = { id: event.pointerId, x: event.clientX, y: event.clientY, xValue: Number(cropX.value), yValue: Number(cropY.value), side, width: rect.width, height: rect.height };
      cropCanvas.setPointerCapture(event.pointerId);
      event.preventDefault();
    });
    cropCanvas.addEventListener('pointermove', (event) => {
      if (!drag || event.pointerId !== drag.id || !cropImage || !drag.width || !drag.height) return;
      const xRange = cropImage.naturalWidth - drag.side;
      const yRange = cropImage.naturalHeight - drag.side;
      if (xRange > 0) cropX.value = String(Math.max(0, Math.min(100, drag.xValue - (event.clientX - drag.x) * drag.side / drag.width / xRange * 100)));
      if (yRange > 0) cropY.value = String(Math.max(0, Math.min(100, drag.yValue - (event.clientY - drag.y) * drag.side / drag.height / yRange * 100)));
      drawCrop(cropCanvas);
      event.preventDefault();
    });
    const endCropDrag = (event) => { if (drag && event.pointerId === drag.id) drag = null; };
    cropCanvas.addEventListener('pointerup', endCropDrag);
    cropCanvas.addEventListener('pointercancel', endCropDrag);
    cropCanvas.addEventListener('lostpointercapture', endCropDrag);
    $('vinylCropCancel').addEventListener('click', () => { loadSequence++; cropImage = null; crop.hidden = true; status.textContent = 'Загрузка отменена.'; });
    $('vinylCropApply').addEventListener('click', () => {
      if (!cropImage) return;
      try {
        const canvas = document.createElement('canvas');
        canvas.width = canvas.height = 512;
        drawCrop(canvas);
        customImage = canvas.toDataURL('image/png');
        cropImage = null; crop.hidden = true; filterFavorites = false;
        showCustom();
        const saved = write('sonar-vinyl-image', customImage);
        select('custom', false);
        const styleSaved = saved && write('sonar-vinyl-style', 'custom');
        status.textContent = styleSaved ? 'Изображение сохранено в этом браузере.' : 'Изображение применено, но не сохранилось в браузере.';
      } catch { status.textContent = 'Не удалось обработать изображение. Попробуй другой файл.'; }
    });
    input.addEventListener('change', () => {
      const file = input.files?.[0];
      if (!file) return;
      input.value = '';
      const request = ++loadSequence;
      cropImage = null; crop.hidden = true;
      if (!['image/png', 'image/jpeg', 'image/webp', 'image/gif'].includes(file.type) || file.size > 5 * 1024 * 1024) {
        status.textContent = 'Выбери PNG, JPEG, WebP или GIF размером до 5 МБ.';
        return;
      }
      const url = URL.createObjectURL(file);
      const image = new Image();
      image.onload = () => {
        URL.revokeObjectURL(url);
        if (request !== loadSequence) return;
        if (!image.naturalWidth || !image.naturalHeight) { status.textContent = 'Не удалось открыть изображение.'; return; }
        cropImage = image; cropZoom.value = '1'; cropX.value = cropY.value = '50';
        try { drawCrop(cropCanvas); crop.hidden = false; status.textContent = 'Настрой область и нажми «Применить».'; }
        catch { cropImage = null; status.textContent = 'Не удалось обработать изображение.'; }
      };
      image.onerror = () => { URL.revokeObjectURL(url); if (request === loadSequence) status.textContent = 'Не удалось открыть изображение. Попробуй другой файл.'; };
      image.src = url;
    });
    const resetConfirm = $('vinylResetConfirm');
    $('vinylReset').addEventListener('click', () => { resetConfirm.hidden = false; $('vinylResetApply').focus(); });
    $('vinylResetCancel').addEventListener('click', () => { resetConfirm.hidden = true; $('vinylReset').focus(); });
    $('vinylResetApply').addEventListener('click', () => {
      const keys = ['style', 'image', 'speed', 'paused', 'reverse', 'effect', 'brand-visible', 'brand-size', 'brand-position', 'favorites', 'random-open'];
      let cleared = true;
      try { keys.forEach((key) => localStorage.removeItem('sonar-vinyl-' + key)); } catch { cleared = false; }
      loadSequence++; cropImage = null; drag = null; crop.hidden = true; input.value = '';
      customImage = ''; favorites = []; filterFavorites = false; randomOnOpen.checked = false; paused = false;
      disc.style.removeProperty('--custom-vinyl-image');
      customButton.querySelector('.vinyl-swatch').style.backgroundImage = '';
      showCustom(); select('photo-01', false); applySpeed(15); setDirection(false);
      effect.value = 'sheen'; disc.dataset.effect = 'sheen';
      visible.checked = true; size.value = '13'; position.value = 'bottom'; applyBrand();
      resetConfirm.hidden = true; showTab(tabs[0]); $('vinylReset').focus();
      status.textContent = cleared ? 'Настройки пластинки сброшены.' : 'Настройки сброшены на странице, но браузер не разрешил очистить сохранённые данные.';
    });
    document.addEventListener('click', (event) => { if (!settings.contains(event.target)) settings.open = false; });
    settings.addEventListener('keydown', (event) => { if (event.key === 'Escape' && settings.open) { settings.open = false; settings.querySelector('summary').focus(); } });
  }
  setupVinylSettings();

  const ui = {
    referenceInput: $('referenceInput'), referenceDrop: $('referenceDrop'), referenceBrowse: $('referenceBrowse'),
    referenceDropTitle: $('referenceDropTitle'), referenceDropHint: $('referenceDropHint'), referenceSummary: $('referenceSummary'),
    libraryInput: $('libraryInput'), libraryDrop: $('libraryDrop'), libraryBrowse: $('libraryBrowse'),
    libraryList: $('libraryList'), libraryCount: $('libraryCount'), sessionStatus: $('sessionStatus'),
    searchButton: $('searchButton'), actionHint: $('actionHint'), progressPanel: $('progressPanel'),
    progressLabel: $('progressLabel'), progressPercent: $('progressPercent'), progressBar: $('progressBar'),
    notice: $('notice'), errorBox: $('errorBox'), resultsSection: $('resultsSection'),
    resultsList: $('resultsList'), resultsCount: $('resultsCount'), resultsTarget: $('resultsTarget'),
    onlineSearchForm: $('onlineSearchForm'), onlineTrack: $('onlineTrack'), onlineArtist: $('onlineArtist'),
    onlineSearchButton: $('onlineSearchButton'), onlineQueryTrackButton: $('onlineQueryTrackButton'), onlineQueryVibeButton: $('onlineQueryVibeButton'),
    onlineVibeForm: $('onlineVibeForm'), onlineVibeSearchButton: $('onlineVibeSearchButton'), onlineVibeLanguage: $('onlineVibeLanguage'),
    onlineVibeEnergy: $('onlineVibeEnergy'), onlineVibeRhythm: $('onlineVibeRhythm'), onlineVibeTimbre: $('onlineVibeTimbre'), onlineVibeHarmony: $('onlineVibeHarmony'),
    onlineVibeEnergyValue: $('onlineVibeEnergyValue'), onlineVibeRhythmValue: $('onlineVibeRhythmValue'), onlineVibeTimbreValue: $('onlineVibeTimbreValue'), onlineVibeHarmonyValue: $('onlineVibeHarmonyValue'),
    onlineLoading: $('onlineLoading'), onlineLoadingTitle: $('onlineLoadingTitle'),
    onlineError: $('onlineError'), onlineMatches: $('onlineMatches'), onlineMatchCount: $('onlineMatchCount'),
    onlineMatchInstructions: $('onlineMatchInstructions'), onlineMatchesGrid: $('onlineMatchesGrid'), onlineResults: $('onlineResults'), onlineResultCount: $('onlineResultCount'),
    onlineResultsHeading: $('onlineResultsHeading'), onlineResultsNote: $('onlineResultsNote'),
    providerStack: $('providerStack'), providerStackHint: $('providerStackHint'), providerActions: $('providerActions'),
    seedMatch: $('seedMatch'), onlineResultsGrid: $('onlineResultsGrid'), onlineWorkbench: $('onlineWorkbench'),
    vibeResultFilters: $('vibeResultFilters'), vibeResultGenre: $('vibeResultGenre'), vibeResultYear: $('vibeResultYear'), vibeHideListened: $('vibeHideListened'), vibeResetFilters: $('vibeResetFilters'),
    retryMusicBrainzError: $('retryMusicBrainzError'), retryMusicBrainzResult: $('retryMusicBrainzResult'), vibeErrorActions: $('vibeErrorActions'), vibeErrorSaved: $('vibeErrorSaved'), vibeErrorAnyLanguage: $('vibeErrorAnyLanguage'),
    resultsViewToolbar: $('resultsViewToolbar'), resultsViewCards: $('resultsViewCards'), resultsViewMap: $('resultsViewMap'),
    relationshipMap: $('relationshipMap'), relationshipMapHeading: $('relationshipMapHeading'), relationshipMapDescription: $('relationshipMapDescription'),
    relationshipMapLegend: $('relationshipMapLegend'), relationshipMapField: $('relationshipMapField'), relationshipMapEdges: $('relationshipMapEdges'),
    relationshipMapCenter: $('relationshipMapCenter'), relationshipMapNodes: $('relationshipMapNodes'), relationshipMapDetail: $('relationshipMapDetail'),
    relationshipMapFootnote: $('relationshipMapFootnote'), relationshipMapReset: $('relationshipMapReset'), relationshipMapInteractionStatus: $('relationshipMapInteractionStatus'),
    relationshipMapRotateLeft: $('relationshipMapRotateLeft'), relationshipMapRotateRight: $('relationshipMapRotateRight'),
    audioWorkbench: $('audioWorkbench'), modeOnlineButton: $('modeOnlineButton'), modeAudioButton: $('modeAudioButton'),
    versionFilter: $('onlineVersionFilter'), matchSort: $('onlineMatchSort'), checkApiButton: $('checkApiButton'),
    apiStatusSummary: $('apiStatusSummary'), apiStatusPanel: $('apiStatusPanel'),
    personalLibrary: $('personalLibrary'), personalLibraryCount: $('personalLibraryCount'),
    searchHistoryList: $('searchHistoryList'), favoritesList: $('favoritesList'),
    clearHistoryButton: $('clearHistoryButton'), clearFavoritesButton: $('clearFavoritesButton'),
    downloadFavoritesButton: $('downloadFavoritesButton'), listenPlatform: $('listenPlatform'), recommendationActions: $('recommendationActions'),
    exportFeedback: $('exportFeedback'), copyRecommendationsButton: $('copyRecommendationsButton'),
    downloadRecommendationsButton: $('downloadRecommendationsButton')
  };

  const weightIds = { vibe: 'weightVibe', rhythm: 'weightRhythm', timbre: 'weightTimbre', harmony: 'weightHarmony' };
  const weightLabels = { vibe: 'Энергия', rhythm: 'Ритм', timbre: 'Тембр', harmony: 'Гармония' };
  const weightColors = { vibe: 'var(--lime)', rhythm: 'var(--mint)', timbre: 'var(--orange)', harmony: 'var(--violet)' };
  const LISTEN_PLATFORM_STORAGE_KEY = 'sonar.listen-platform.v1';
  const LISTEN_PLATFORM_LABELS = {
    apple: 'Apple Music', spotify: 'Spotify', youtube: 'YouTube Music',
    yandex: 'Яндекс Музыка', deezer: 'Deezer', soundcloud: 'SoundCloud'
  };
  const state = {
    reference: null, library: [], busy: false, resultsReady: false, audioContext: null, mode: 'online',
    onlineBusy: false, onlineQuery: null, onlineSearchMode: 'track', matchOptions: [], favoriteCandidates: new Map(),
    searchHistory: [], favorites: [], currentRecommendationData: null, currentResultsRaw: null, listenedTracks: [],
    recommendationView: 'cards', relationshipMapSelection: 0, relationshipMapPositions: [], relationshipMapRotation: 0
  };

  function fileIsAudio(file) {
    return !!file && (file.type.startsWith('audio/') || /\.(mp3|wav|wave|m4a|aac|ogg|oga|opus|flac|aiff|aif|webm)$/i.test(file.name));
  }

  function fileKey(file) {
    return `${file.name}\u0000${file.size}\u0000${file.lastModified}`;
  }

  function sameAsReference(entry) {
    if (!state.reference || !entry) return false;
    return entry.file === state.reference.file || fileKey(entry.file) === fileKey(state.reference.file);
  }

  function humanSize(bytes) {
    if (!Number.isFinite(bytes) || bytes <= 0) return 'размер неизвестен';
    if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024))} КБ`;
    return `${(bytes / (1024 * 1024)).toFixed(1).replace('.', ',')} МБ`;
  }

  function cleanTitle(filename) {
    return filename.replace(/\.[^.]+$/, '').replace(/[._]+/g, ' ').replace(/\s+/g, ' ').trim() || filename;
  }

  function formatDuration(seconds) {
    if (!Number.isFinite(seconds)) return 'длительность неизвестна';
    const whole = Math.round(seconds);
    const minutes = Math.floor(whole / 60);
    const rest = whole % 60;
    return `${minutes}:${String(rest).padStart(2, '0')}`;
  }

  function escapeHTML(value) {
    return String(value).replace(/[&<>"']/g, (char) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[char]);
  }

  function setNotice(message) {
    ui.notice.textContent = message;
    ui.notice.hidden = !message;
    if (message) ui.errorBox.hidden = true;
  }

  function setError(message) {
    ui.errorBox.textContent = message;
    ui.errorBox.hidden = !message;
    if (message) ui.notice.hidden = true;
  }

  function clearMessages() {
    ui.notice.hidden = true;
    ui.notice.textContent = '';
    ui.errorBox.hidden = true;
    ui.errorBox.textContent = '';
  }

  function invalidateResults() {
    state.resultsReady = false;
    ui.resultsSection.hidden = true;
    ui.resultsList.replaceChildren();
    clearMessages();
  }

  function createEntry(file) {
    return { id: `${Date.now()}-${Math.random().toString(36).slice(2)}`, file, url: URL.createObjectURL(file), features: null, error: null };
  }

  function addReference(file) {
    if (!file) return;
    if (!fileIsAudio(file)) {
      setError('Похоже, это не аудиофайл. Выбери MP3, WAV, M4A, OGG или другой аудиоформат.');
      return;
    }
    if (file.size > MAX_FILE_SIZE) {
      setError('Этот файл больше 120 МБ. Для прототипа выбери файл поменьше.');
      return;
    }
    if (state.reference) URL.revokeObjectURL(state.reference.url);
    state.reference = createEntry(file);
    invalidateResults();
    renderReference();
    renderLibrary();
    updateControls();
  }

  function addLibraryFiles(fileList) {
    const files = Array.from(fileList || []);
    let added = 0;
    const rejected = [];
    for (const file of files) {
      if (!fileIsAudio(file)) {
        rejected.push(file.name);
        continue;
      }
      if (file.size > MAX_FILE_SIZE) {
        rejected.push(`${file.name} (больше 120 МБ)`);
        continue;
      }
      if (state.library.some((entry) => fileKey(entry.file) === fileKey(file))) continue;
      if (state.library.length >= MAX_LIBRARY) {
        setNotice(`В этой сессии можно сравнить до ${MAX_LIBRARY} файлов. Удали лишние или начни новую подборку.`);
        break;
      }
      state.library.push(createEntry(file));
      added += 1;
    }
    if (added) invalidateResults();
    renderLibrary();
    updateControls();
    if (rejected.length) {
      const preview = rejected.slice(0, 3).join(', ');
      setNotice(`Пропущены неподдерживаемые файлы: ${preview}${rejected.length > 3 ? ` и ещё ${rejected.length - 3}` : ''}.`);
    }
    if (!added && !rejected.length && files.length) setNotice('Такие файлы уже добавлены в библиотеку.');
  }

  function renderReference() {
    const entry = state.reference;
    if (!entry) {
      ui.referenceSummary.hidden = true;
      ui.referenceDrop.hidden = false;
      ui.referenceDropTitle.textContent = 'Перетащи трек сюда';
      ui.referenceDropHint.textContent = 'или выбери файл на устройстве';
      return;
    }
    ui.referenceDrop.hidden = true;
    ui.referenceSummary.hidden = false;
    ui.referenceSummary.innerHTML = `
      <div class="file-summary-top">
        <span class="file-icon" aria-hidden="true">♫</span>
        <span class="file-main"><span class="file-title" title="${escapeHTML(entry.file.name)}">${escapeHTML(entry.file.name)}</span><span class="file-sub">${humanSize(entry.file.size)} · ${escapeHTML(entry.file.type || 'аудиофайл')}</span></span>
        <button class="icon-button" id="removeReference" type="button" aria-label="Убрать опорный трек" title="Убрать">×</button>
      </div>
      <audio class="file-audio" controls preload="metadata" src="${entry.url}" aria-label="Прослушать опорный трек"></audio>`;
    $('removeReference').addEventListener('click', () => {
      if (state.busy) return;
      URL.revokeObjectURL(state.reference.url);
      state.reference = null;
      invalidateResults();
      renderReference();
      renderLibrary();
      updateControls();
    });
  }

  function renderLibrary() {
    const available = state.library;
    const n = available.length;
    ui.libraryCount.textContent = `${n} ${n === 1 ? 'трек' : (n > 1 && n < 5 ? 'трека' : 'треков')}`;
    if (!n) {
      ui.libraryList.innerHTML = '<div class="library-empty">Пока пусто — добавь свою подборку аудиофайлов.</div>';
      return;
    }
    ui.libraryList.innerHTML = available.map((entry) => {
      const extra = entry.features ? ` · ${entry.features.bpm ? `${Math.round(entry.features.bpm)} BPM` : 'звучание проанализировано'}` : (entry.error ? ' · ошибка чтения' : ' · готов к анализу');
      return `<div class="library-row" data-entry-id="${escapeHTML(entry.id)}">
        <span class="library-row-icon" aria-hidden="true">♫</span>
        <span class="library-row-copy"><span class="library-row-name" title="${escapeHTML(entry.file.name)}">${escapeHTML(entry.file.name)}</span><span class="library-row-meta">${humanSize(entry.file.size)}${extra}</span></span>
        <button class="icon-button remove-library" data-remove-id="${escapeHTML(entry.id)}" type="button" aria-label="Убрать ${escapeHTML(entry.file.name)}" title="Убрать">×</button>
      </div>`;
    }).join('');
    ui.libraryList.querySelectorAll('.remove-library').forEach((button) => {
      button.addEventListener('click', () => {
        if (state.busy) return;
        const entry = state.library.find((item) => item.id === button.dataset.removeId);
        if (entry) URL.revokeObjectURL(entry.url);
        state.library = state.library.filter((item) => item.id !== button.dataset.removeId);
        invalidateResults();
        renderLibrary();
        updateControls();
      });
    });
  }

  function updateControls() {
    const candidates = state.library.filter((entry) => !sameAsReference(entry));
    const ready = !!state.reference && candidates.length > 0;
    ui.searchButton.disabled = state.busy || !ready;
    ui.searchButton.querySelector('.button-label').textContent = state.busy ? 'Идёт анализ…' : 'Найти похожие';
    if (state.busy) {
      ui.sessionStatus.textContent = 'АНАЛИЗИРУЮ ЗВУК';
      ui.sessionStatus.parentElement.classList.add('working');
      ui.sessionStatus.parentElement.classList.remove('ready');
    } else if (ready) {
      ui.sessionStatus.textContent = 'МОЖНО ИСКАТЬ';
      ui.sessionStatus.parentElement.classList.remove('working');
      ui.sessionStatus.parentElement.classList.add('ready');
    } else {
      ui.sessionStatus.textContent = 'ГОТОВ К ЗВУКУ';
      ui.sessionStatus.parentElement.classList.remove('working', 'ready');
    }
    if (state.busy) ui.actionHint.textContent = 'Сравниваю звуковые отпечатки — не закрывай эту вкладку.';
    else if (!state.reference && !state.library.length) ui.actionHint.textContent = 'Добавь опорный трек и свою папку с музыкой.';
    else if (!state.reference) ui.actionHint.textContent = 'Теперь добавь опорный трек, который нужно сопоставить.';
    else if (!candidates.length) ui.actionHint.textContent = 'Добавь в библиотеку хотя бы один другой трек.';
    else ui.actionHint.textContent = `Готово сравнить с ${candidates.length} ${candidates.length === 1 ? 'треком' : 'треками'}.`;
  }

  function setupDropzone(zone, input, onFiles) {
    zone.addEventListener('click', (event) => {
      if (event.target.closest('button')) return;
      input.click();
    });
    zone.addEventListener('keydown', (event) => {
      if (event.key === 'Enter' || event.key === ' ') {
        event.preventDefault();
        input.click();
      }
    });
    zone.addEventListener('dragover', (event) => {
      event.preventDefault();
      zone.classList.add('drag-over');
    });
    zone.addEventListener('dragleave', (event) => {
      if (!zone.contains(event.relatedTarget)) zone.classList.remove('drag-over');
    });
    zone.addEventListener('drop', (event) => {
      event.preventDefault();
      zone.classList.remove('drag-over');
      onFiles(event.dataTransfer.files);
    });
  }

  ui.referenceBrowse.addEventListener('click', () => ui.referenceInput.click());
  ui.libraryBrowse.addEventListener('click', () => ui.libraryInput.click());
  setupDropzone(ui.referenceDrop, ui.referenceInput, (files) => addReference(Array.from(files || [])[0]));
  setupDropzone(ui.libraryDrop, ui.libraryInput, addLibraryFiles);
  ui.referenceInput.addEventListener('change', () => { addReference(ui.referenceInput.files[0]); ui.referenceInput.value = ''; });
  ui.libraryInput.addEventListener('change', () => { addLibraryFiles(ui.libraryInput.files); ui.libraryInput.value = ''; });

  for (const [group, id] of Object.entries(weightIds)) {
    const input = $(id);
    const output = $(`${id}Value`);
    input.addEventListener('input', () => {
      output.value = `${input.value}%`;
      output.textContent = `${input.value}%`;
      if (state.resultsReady) renderResults(false);
    });
  }

  function setProgress(percent, label) {
    const bounded = Math.max(0, Math.min(100, Math.round(percent)));
    ui.progressPanel.hidden = false;
    ui.progressLabel.textContent = label;
    ui.progressPercent.textContent = `${bounded}%`;
    ui.progressBar.style.width = `${bounded}%`;
  }

  function yieldToBrowser() {
    return new Promise((resolve) => setTimeout(resolve, 20));
  }

  function getAudioContext() {
    if (!state.audioContext) {
      const AudioContextClass = window.AudioContext || window.webkitAudioContext;
      if (!AudioContextClass) throw new Error('В этом браузере нет Web Audio API. Попробуй актуальную версию Chrome, Edge или Firefox.');
      state.audioContext = new AudioContextClass();
    }
    return state.audioContext;
  }

  async function decodeFile(file) {
    const context = getAudioContext();
    let buffer;
    try {
      buffer = await context.decodeAudioData(await file.arrayBuffer());
    } catch (_) {
      throw new Error('Браузер не смог прочитать аудио. Попробуй MP3 или WAV, либо открой программу в Chrome/Edge.');
    }
    if (buffer.duration > 15 * 60) throw new Error('Для прототипа длина аудио ограничена 15 минутами.');
    if (buffer.length < buffer.sampleRate * 2) throw new Error('Трек слишком короткий для сравнения (нужно хотя бы 2 секунды).');
    return buffer;
  }

  function toMonoAtRate(audioBuffer, targetRate) {
    const sourceRate = audioBuffer.sampleRate;
    const length = audioBuffer.length;
    const channelCount = audioBuffer.numberOfChannels;
    const mono = new Float32Array(length);
    for (let channel = 0; channel < channelCount; channel += 1) {
      const data = audioBuffer.getChannelData(channel);
      const gain = 1 / channelCount;
      for (let i = 0; i < length; i += 1) mono[i] += data[i] * gain;
    }
    if (sourceRate === targetRate) return mono;
    const ratio = sourceRate / targetRate;
    const outputLength = Math.max(1, Math.floor(length / ratio));
    const output = new Float32Array(outputLength);
    if (ratio > 1.35) {
      // Усреднение в небольшом окне подавляет алиасинг при уменьшении частоты.
      for (let i = 0; i < outputLength; i += 1) {
        const start = i * ratio;
        const end = (i + 1) * ratio;
        const first = Math.floor(start);
        const last = Math.min(length - 1, Math.ceil(end) - 1);
        let weighted = 0;
        let weightTotal = 0;
        for (let j = first; j <= last; j += 1) {
          const overlap = Math.max(0, Math.min(end, j + 1) - Math.max(start, j));
          weighted += mono[j] * overlap;
          weightTotal += overlap;
        }
        output[i] = weightTotal ? weighted / weightTotal : 0;
      }
    } else {
      for (let i = 0; i < outputLength; i += 1) {
        const position = i * ratio;
        const left = Math.floor(position);
        const fraction = position - left;
        const a = mono[Math.min(length - 1, left)];
        const b = mono[Math.min(length - 1, left + 1)];
        output[i] = a + (b - a) * fraction;
      }
    }
    return output;
  }

  function makeMelFilters(sampleRate, fftSize, bandCount) {
    const minHz = 55;
    const maxHz = Math.min(5000, sampleRate / 2 - 20);
    const hzToMel = (hz) => 2595 * Math.log10(1 + hz / 700);
    const melToHz = (mel) => 700 * (10 ** (mel / 2595) - 1);
    const lowMel = hzToMel(minHz);
    const highMel = hzToMel(maxHz);
    const points = Array.from({ length: bandCount + 2 }, (_, i) => melToHz(lowMel + (highMel - lowMel) * i / (bandCount + 1)));
    return Array.from({ length: bandCount }, (_, band) => {
      const left = points[band];
      const center = points[band + 1];
      const right = points[band + 2];
      const start = Math.max(1, Math.floor(left * fftSize / sampleRate));
      const end = Math.min(fftSize / 2, Math.ceil(right * fftSize / sampleRate));
      const values = [];
      for (let bin = start; bin <= end; bin += 1) {
        const hz = bin * sampleRate / fftSize;
        const weight = hz <= center ? (hz - left) / Math.max(1e-9, center - left) : (right - hz) / Math.max(1e-9, right - center);
        values.push([bin, Math.max(0, weight)]);
      }
      return values;
    });
  }

  const MEL_FILTERS = makeMelFilters(TARGET_RATE, FFT_SIZE, MEL_BANDS);
  const HANN = Float32Array.from({ length: FFT_SIZE }, (_, i) => 0.5 - 0.5 * Math.cos(2 * Math.PI * i / (FFT_SIZE - 1)));
  const FFT_TWIDDLES = [];
  for (let size = 2; size <= FFT_SIZE; size *= 2) {
    const half = size / 2;
    const cos = new Float32Array(half);
    const sin = new Float32Array(half);
    for (let i = 0; i < half; i += 1) {
      const angle = -2 * Math.PI * i / size;
      cos[i] = Math.cos(angle);
      sin[i] = Math.sin(angle);
    }
    FFT_TWIDDLES.push({ size, cos, sin });
  }

  function fft(real, imag) {
    const n = real.length;
    let j = 0;
    for (let i = 1; i < n; i += 1) {
      let bit = n >> 1;
      while (j & bit) { j ^= bit; bit >>= 1; }
      j ^= bit;
      if (i < j) {
        let temp = real[i]; real[i] = real[j]; real[j] = temp;
        temp = imag[i]; imag[i] = imag[j]; imag[j] = temp;
      }
    }
    for (const stage of FFT_TWIDDLES) {
      const half = stage.size >> 1;
      for (let start = 0; start < n; start += stage.size) {
        for (let k = 0; k < half; k += 1) {
          const even = start + k;
          const odd = even + half;
          const tr = real[odd] * stage.cos[k] - imag[odd] * stage.sin[k];
          const ti = real[odd] * stage.sin[k] + imag[odd] * stage.cos[k];
          real[odd] = real[even] - tr;
          imag[odd] = imag[even] - ti;
          real[even] += tr;
          imag[even] += ti;
        }
      }
    }
  }

  function estimateTempo(signal, sampleRate) {
    const windowSize = 512;
    const hop = 256;
    const count = Math.floor((signal.length - windowSize) / hop) + 1;
    if (count < 100) return { bpm: null, confidence: 0 };
    const envelope = new Float32Array(count);
    for (let frame = 0; frame < count; frame += 1) {
      const start = frame * hop;
      let sum = 0;
      for (let i = 0; i < windowSize; i += 1) {
        const value = signal[start + i];
        sum += value * value;
      }
      envelope[frame] = Math.log(1e-5 + Math.sqrt(sum / windowSize));
    }
    const novelty = new Float32Array(count);
    let mean = 0;
    for (let i = 1; i < count; i += 1) {
      const rise = Math.max(0, envelope[i] - envelope[i - 1]);
      novelty[i] = rise;
      mean += rise;
    }
    mean /= Math.max(1, count - 1);
    let variance = 0;
    for (let i = 0; i < count; i += 1) {
      novelty[i] = Math.max(0, novelty[i] - mean * 0.65);
      variance += novelty[i] * novelty[i];
    }
    if (variance < 1e-9) return { bpm: null, confidence: 0 };
    const framesPerSecond = sampleRate / hop;
    const minLag = Math.max(1, Math.round(framesPerSecond * 60 / 180));
    const maxLag = Math.round(framesPerSecond * 60 / 60);
    let bestLag = 0;
    let bestScore = -1;
    for (let lag = minLag; lag <= maxLag; lag += 1) {
      let dot = 0;
      let leftPower = 0;
      let rightPower = 0;
      for (let i = lag; i < count; i += 1) {
        const left = novelty[i];
        const right = novelty[i - lag];
        dot += left * right;
        leftPower += left * left;
        rightPower += right * right;
      }
      const correlation = dot / (Math.sqrt(leftPower * rightPower) + 1e-12);
      const bpm = framesPerSecond * 60 / lag;
      // Небольшая поддержка кратных пульсаций снижает ошибки вдвое/вчетверо.
      let harmonicSupport = 0;
      const doubleLag = lag * 2;
      if (doubleLag <= maxLag * 2) {
        let d = 0, a = 0, b = 0;
        for (let i = doubleLag; i < count; i += 1) {
          const x = novelty[i], y = novelty[i - doubleLag];
          d += x * y; a += x * x; b += y * y;
        }
        if (a && b) harmonicSupport = d / (Math.sqrt(a * b) + 1e-12);
      }
      const score = correlation + harmonicSupport * 0.08;
      if (bpm >= 58 && bpm <= 185 && score > bestScore) { bestScore = score; bestLag = lag; }
    }
    if (!bestLag || bestScore < 0.045) return { bpm: null, confidence: Math.max(0, bestScore) };
    return { bpm: framesPerSecond * 60 / bestLag, confidence: Math.max(0, Math.min(1, bestScore)) };
  }

  function analyzeSignal(signal, duration) {
    if (signal.length < FFT_SIZE) throw new Error('Трек слишком короткий для анализа.');
    const availableFrames = Math.floor((signal.length - FFT_SIZE) / 1024) + 1;
    const frameCount = Math.min(MAX_SPECTRAL_FRAMES, Math.max(1, availableFrames));
    const real = new Float32Array(FFT_SIZE);
    const imag = new Float32Array(FFT_SIZE);
    const binCount = FFT_SIZE / 2 + 1;
    const magnitudes = new Float32Array(binCount);
    const powers = new Float32Array(binCount);
    const mfccSum = new Float64Array(MFCC_COUNT);
    const mfccSquareSum = new Float64Array(MFCC_COUNT);
    const chroma = new Float64Array(12);
    const stats = { energy: 0, energySquare: 0, brightness: 0, rolloff: 0, flatness: 0, zcr: 0 };
    let chromaMass = 0;
    const nyquist = TARGET_RATE / 2;
    const maxBin = Math.min(binCount - 1, Math.floor(5000 * FFT_SIZE / TARGET_RATE));

    for (let frameIndex = 0; frameIndex < frameCount; frameIndex += 1) {
      const start = frameCount === 1 ? 0 : Math.round((signal.length - FFT_SIZE) * frameIndex / (frameCount - 1));
      let square = 0;
      let crossings = 0;
      let previous = signal[start];
      for (let i = 0; i < FFT_SIZE; i += 1) {
        const sample = signal[start + i];
        square += sample * sample;
        if (i > 0 && ((sample >= 0 && previous < 0) || (sample < 0 && previous >= 0))) crossings += 1;
        previous = sample;
        real[i] = sample * HANN[i];
        imag[i] = 0;
      }
      const rms = Math.sqrt(square / FFT_SIZE);
      stats.energy += Math.log(1e-4 + rms);
      stats.energySquare += Math.log(1e-4 + rms) ** 2;
      stats.zcr += crossings / FFT_SIZE;
      fft(real, imag);

      let magSum = 0;
      let weightedFreq = 0;
      let totalPower = 0;
      let logPower = 0;
      let powerCount = 0;
      for (let bin = 1; bin <= maxBin; bin += 1) {
        const mag = Math.hypot(real[bin], imag[bin]);
        const power = mag * mag;
        magnitudes[bin] = mag;
        powers[bin] = power;
        const hz = bin * TARGET_RATE / FFT_SIZE;
        magSum += mag;
        weightedFreq += hz * mag;
        totalPower += power;
        logPower += Math.log(power + 1e-16);
        powerCount += 1;
        if (hz >= 65) {
          const note = ((Math.round(69 + 12 * Math.log2(hz / 440)) % 12) + 12) % 12;
          const tonalWeight = mag / Math.sqrt(hz);
          chroma[note] += tonalWeight;
          chromaMass += tonalWeight;
        }
      }
      const brightness = magSum ? (weightedFreq / magSum) / nyquist : 0;
      stats.brightness += brightness;
      let cumulative = 0;
      let rolloffBin = 1;
      const threshold = totalPower * 0.85;
      for (let bin = 1; bin <= maxBin; bin += 1) {
        cumulative += powers[bin];
        if (cumulative >= threshold) { rolloffBin = bin; break; }
      }
      stats.rolloff += (rolloffBin * TARGET_RATE / FFT_SIZE) / nyquist;
      const flatness = powerCount && totalPower ? Math.exp(logPower / powerCount) / (totalPower / powerCount) : 0;
      stats.flatness += Math.max(0, Math.min(1, flatness));

      const melLogs = new Float64Array(MEL_BANDS);
      for (let band = 0; band < MEL_BANDS; band += 1) {
        let sum = 0;
        for (const [bin, weight] of MEL_FILTERS[band]) sum += powers[bin] * weight;
        melLogs[band] = Math.log(sum + 1e-12);
      }
      for (let coefficient = 1; coefficient <= MFCC_COUNT; coefficient += 1) {
        let value = 0;
        for (let band = 0; band < MEL_BANDS; band += 1) {
          value += melLogs[band] * Math.cos(Math.PI * coefficient * (band + 0.5) / MEL_BANDS);
        }
        value *= Math.sqrt(2 / MEL_BANDS);
        mfccSum[coefficient - 1] += value;
        mfccSquareSum[coefficient - 1] += value * value;
      }
    }

    const divisor = frameCount;
    const mfcc = Array.from({ length: MFCC_COUNT }, (_, i) => mfccSum[i] / divisor);
    const rmsLogMean = stats.energy / divisor;
    const rmsLogStd = Math.sqrt(Math.max(0, stats.energySquare / divisor - rmsLogMean * rmsLogMean));
    const normalizedChroma = Array.from(chroma, (value) => chromaMass ? value / chromaMass : 1 / 12);
    const tempo = estimateTempo(signal, TARGET_RATE);
    return {
      duration,
      bpm: tempo.bpm,
      tempoConfidence: tempo.confidence,
      energy: rmsLogMean,
      dynamics: rmsLogStd,
      brightness: stats.brightness / divisor,
      rolloff: stats.rolloff / divisor,
      flatness: stats.flatness / divisor,
      zcr: stats.zcr / divisor,
      mfcc,
      chroma: normalizedChroma,
      frameCount
    };
  }

  async function analyzeFile(file) {
    const buffer = await decodeFile(file);
    const mono = toMonoAtRate(buffer, TARGET_RATE);
    return analyzeSignal(mono, buffer.duration);
  }

  function weights() {
    return Object.fromEntries(Object.entries(weightIds).map(([key, id]) => [key, Number($(id).value)]));
  }

  function scalarSimilarity(a, b, all, key, floor) {
    const values = all.map((item) => item[key]).filter(Number.isFinite);
    let scale = floor;
    if (values.length >= 6) {
      const mean = values.reduce((sum, value) => sum + value, 0) / values.length;
      const variance = values.reduce((sum, value) => sum + (value - mean) ** 2, 0) / values.length;
      scale = Math.max(floor, Math.sqrt(variance) * 1.1);
    }
    const distance = Math.min(6, Math.abs(a[key] - b[key]) / scale);
    return Math.exp(-0.5 * distance * distance);
  }

  function cosineSimilarity(left, right) {
    let dot = 0, leftNorm = 0, rightNorm = 0;
    for (let i = 0; i < Math.min(left.length, right.length); i += 1) {
      dot += left[i] * right[i];
      leftNorm += left[i] * left[i];
      rightNorm += right[i] * right[i];
    }
    if (!leftNorm || !rightNorm) return 0.5;
    return Math.max(0, Math.min(1, dot / (Math.sqrt(leftNorm * rightNorm) + 1e-12)));
  }

  function tempoSimilarity(a, b) {
    if (!a.bpm && !b.bpm) return 0.48;
    if (!a.bpm || !b.bpm) return 0.36;
    const ratio = a.bpm / b.bpm;
    const difference = Math.min(Math.abs(Math.log(ratio)), Math.abs(Math.log(ratio / 2)), Math.abs(Math.log(ratio * 2)));
    let similarity = Math.exp(-0.5 * (difference / 0.28) ** 2);
    const confidence = Math.min(a.tempoConfidence || 0, b.tempoConfidence || 0);
    if (confidence < 0.08) similarity = 0.45 + similarity * 0.35;
    return similarity;
  }

  function groupSimilarities(reference, candidate, all) {
    const mood = [
      scalarSimilarity(reference, candidate, all, 'energy', 0.52),
      scalarSimilarity(reference, candidate, all, 'brightness', 0.105),
      scalarSimilarity(reference, candidate, all, 'flatness', 0.28),
      scalarSimilarity(reference, candidate, all, 'dynamics', 0.22)
    ].reduce((sum, value) => sum + value, 0) / 4;
    const timbreValues = [];
    for (let i = 0; i < MFCC_COUNT; i += 1) {
      const keyed = all.map((item) => ({ mfccValue: item.mfcc[i] }));
      timbreValues.push(scalarSimilarity({ mfccValue: reference.mfcc[i] }, { mfccValue: candidate.mfcc[i] }, keyed, 'mfccValue', 4.5));
    }
    timbreValues.push(scalarSimilarity(reference, candidate, all, 'zcr', 0.045));
    timbreValues.push(scalarSimilarity(reference, candidate, all, 'rolloff', 0.14));
    const timbre = timbreValues.reduce((sum, value) => sum + value, 0) / timbreValues.length;
    const rhythm = tempoSimilarity(reference, candidate);
    const cosine = cosineSimilarity(reference.chroma, candidate.chroma);
    const harmony = Math.max(0, Math.min(1, (cosine - 0.28) / 0.72));
    return { vibe: mood, rhythm, timbre, harmony };
  }

  function scoreCandidate(reference, candidate, all) {
    const groups = groupSimilarities(reference, candidate.features, all);
    const selectedWeights = weights();
    const total = Object.values(selectedWeights).reduce((sum, value) => sum + value, 0);
    const weighted = total > 0
      ? Object.entries(groups).reduce((sum, [key, value]) => sum + value * selectedWeights[key], 0) / total
      : Object.values(groups).reduce((sum, value) => sum + value, 0) / 4;
    return { ...candidate, groups, score: weighted };
  }

  function reasonTags(groups) {
    return Object.entries(groups)
      .sort((a, b) => b[1] - a[1])
      .slice(0, 3)
      .map(([key]) => `<span class="reason-tag" style="--tag-color:${weightColors[key]}">${weightLabels[key]}</span>`)
      .join('');
  }

  function renderResults(animate = true) {
    if (!state.reference || !state.reference.features) return;
    const candidates = state.library.filter((entry) => entry.features && !sameAsReference(entry));
    if (!candidates.length) return;
    const allFeatures = [state.reference.features, ...candidates.map((entry) => entry.features)];
    const ranked = candidates.map((entry) => scoreCandidate(state.reference.features, entry, allFeatures)).sort((a, b) => b.score - a.score);
    const shown = ranked.slice(0, 10);
    ui.resultsTarget.textContent = cleanTitle(state.reference.file.name);
    ui.resultsCount.textContent = `${shown.length} ${shown.length === 1 ? 'совпадение' : (shown.length > 1 && shown.length < 5 ? 'совпадения' : 'совпадений')}`;
    ui.resultsList.innerHTML = shown.map((entry, index) => {
      const percent = Math.round(entry.score * 100);
      const bpm = entry.features.bpm ? `${Math.round(entry.features.bpm)} BPM` : 'темп не определён';
      const duration = formatDuration(entry.features.duration);
      return `<article class="result-card">
        <span class="result-rank">${String(index + 1).padStart(2, '0')}</span>
        <div class="result-title-block"><span class="result-title" title="${escapeHTML(entry.file.name)}">${escapeHTML(cleanTitle(entry.file.name))}</span><span class="result-meta">${bpm} · ${duration}</span></div>
        <div class="score-wrap result-score"><div class="score-line"><span class="score-value">${percent}%</span><span class="score-label">сходство</span></div><div class="score-bar"><span style="width:${percent}%"></span></div></div>
        <div class="result-tags">${reasonTags(entry.groups)}</div>
        <audio class="result-audio" controls preload="none" src="${entry.url}" aria-label="Прослушать ${escapeHTML(cleanTitle(entry.file.name))}"></audio>
      </article>`;
    }).join('');
    if (!animate) {
      ui.resultsList.querySelectorAll('.result-card').forEach((card) => {
        card.style.animation = 'none';
        const scoreBar = card.querySelector('.score-bar > span');
        if (scoreBar) scoreBar.style.animation = 'none';
      });
    }
    ui.resultsSection.hidden = false;
  }

  async function runSearch() {
    if (state.busy) return;
    const reference = state.reference;
    const candidates = state.library.filter((entry) => !sameAsReference(entry));
    if (!reference || !candidates.length) return;
    state.busy = true;
    state.resultsReady = false;
    ui.resultsSection.hidden = true;
    clearMessages();
    updateControls();
    ui.searchButton.disabled = true;
    setProgress(2, 'Подготавливаю аудио…');
    let failures = [];
    try {
      await yieldToBrowser();
      if (!reference.features) {
        setProgress(8, `Слушаю опорный трек: ${cleanTitle(reference.file.name)}`);
        reference.features = await analyzeFile(reference.file);
      }
      let finished = 0;
      for (const entry of candidates) {
        if (!entry.features) {
          const percent = 12 + Math.round((finished / Math.max(1, candidates.length)) * 78);
          setProgress(percent, `Сравниваю: ${cleanTitle(entry.file.name)}`);
          await yieldToBrowser();
          try {
            entry.features = await analyzeFile(entry.file);
            entry.error = null;
          } catch (error) {
            entry.error = error.message || 'Не удалось прочитать файл.';
            failures.push(`${entry.file.name}: ${entry.error}`);
          }
        }
        finished += 1;
        setProgress(12 + Math.round((finished / Math.max(1, candidates.length)) * 78), `Обработано ${finished} из ${candidates.length}`);
        if (finished % 5 === 0) renderLibrary();
      }
      renderLibrary();
      const successful = candidates.filter((entry) => entry.features);
      if (!successful.length) throw new Error('Не получилось прочитать ни один трек из папки. Попробуй MP3 или WAV в актуальном Chrome/Edge.');
      setProgress(100, 'Готово — сортирую по сходству');
      await yieldToBrowser();
      state.resultsReady = true;
      renderResults();
      if (failures.length) {
        const first = failures.slice(0, 2).join(' · ');
        setNotice(`Проанализировано ${successful.length} треков. Не удалось прочитать ${failures.length}: ${first}${failures.length > 2 ? ' …' : ''}`);
      }
      if (!successful.length) ui.resultsSection.hidden = true;
    } catch (error) {
      setError(error.message || 'Не удалось выполнить анализ. Попробуй другой аудиофайл.');
    } finally {
      state.busy = false;
      setTimeout(() => { ui.progressPanel.hidden = true; }, 650);
      updateControls();
    }
  }

  function setSearchMode(mode) {
    state.mode = mode;
    const online = mode === 'online';
    ui.onlineWorkbench.hidden = !online;
    ui.audioWorkbench.hidden = online;
    ui.modeOnlineButton.classList.toggle('active', online);
    ui.modeAudioButton.classList.toggle('active', !online);
    ui.modeOnlineButton.setAttribute('aria-pressed', String(online));
    ui.modeAudioButton.setAttribute('aria-pressed', String(!online));
  }

  function safeExternalId(value) {
    return String(value || '').replace(/[^a-f0-9-]/gi, '');
  }

  function safeProviderUrl(value) {
    try {
      const url = new URL(String(value || ''));
      const spotify = url.origin === 'https://open.spotify.com' && /^\/track\/[A-Za-z0-9]+$/.test(url.pathname);
      const youtube = ['https://www.youtube.com', 'https://youtube.com'].includes(url.origin)
        && url.pathname === '/watch' && /^[A-Za-z0-9_-]{11}$/.test(url.searchParams.get('v') || '');
      const deezer = ['https://www.deezer.com', 'https://deezer.com'].includes(url.origin)
        && /^\/track\/\d{1,24}$/.test(url.pathname);
      return spotify || youtube || deezer ? url.href : '';
    } catch (_) { return ''; }
  }

  function coverArt(releaseMbid, className = 'online-cover', artworkUrl = '') {
    const id = safeExternalId(releaseMbid);
    const validMbid = /^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$/i.test(id);
    const candidateArtworkUrl = String(artworkUrl || '').trim();
    const validArtworkUrl = /^https:\/\/(?:is\d+-ssl\.mzstatic\.com\/image\/|cdn-images\.dzcdn\.net\/images\/cover\/|i\.scdn\.co\/|i\.ytimg\.com\/vi\/[a-z0-9_-]{11}\/|yt3\.ggpht\.com\/)/i.test(candidateArtworkUrl);
    const imageUrl = validArtworkUrl ? candidateArtworkUrl : (validMbid ? `https://coverartarchive.org/release/${id}/front-250` : '');
    const image = imageUrl
      ? `<img class="cover-art" src="${escapeHTML(imageUrl)}" alt="" loading="lazy" decoding="async" referrerpolicy="no-referrer" onerror="this.remove()">`
      : '';
    const badge = className === 'seed-cover' ? '<span class="seed-check">✓</span>' : '';
    return `<span class="${className}" aria-hidden="true"><span class="cover-fallback">♫</span>${image}${badge}</span>`;
  }

  function platformSearchLinks(title, artist, className = 'online-links', exactUrl = '', exactLabel = '') {
    const query = encodeURIComponent(`${title || ''} ${artist || ''}`.trim());
    const links = [
      ['Apple Music', `https://music.apple.com/search?term=${query}`],
      ['Spotify', `https://open.spotify.com/search/${query}`],
      ['YouTube Music', `https://music.youtube.com/search?q=${query}`],
      ['Яндекс Музыка', `https://music.yandex.ru/search?text=${query}`],
      ['Deezer', `https://www.deezer.com/search/${query}`],
      ['SoundCloud', `https://soundcloud.com/search/sounds?q=${query}`]
    ];
    if (exactUrl) links.unshift([exactLabel || 'Открыть найденную запись', exactUrl]);
    return `<div class="${className}" aria-label="Искать на музыкальных площадках">${links.map(([name, url]) => `<a class="platform-link" href="${escapeHTML(url)}" target="_top" rel="noreferrer">${escapeHTML(name)} <span class="external-arrow">↗</span></a>`).join('')}</div>`;
  }

  const HISTORY_STORAGE_KEY = 'sonar.search-history.v1';
  const FAVORITES_STORAGE_KEY = 'sonar.favorites.v1';
  const LISTENED_STORAGE_KEY = 'sonar.listened-tracks.v1';

  function readStoredArray(key, limit) {
    try {
      const value = JSON.parse(window.localStorage.getItem(key) || '[]');
      return Array.isArray(value) ? value.slice(0, limit) : [];
    } catch (_) { return []; }
  }

  function writeStoredArray(key, value) {
    try { window.localStorage.setItem(key, JSON.stringify(value)); }
    catch (_) { /* Private browsing or storage quota: the current session still works. */ }
  }

  function safeMbid(value) {
    const id = String(value || '').trim();
    return /^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$/i.test(id) ? id : '';
  }

  function numericScore(value) {
    if (value === null || value === undefined || value === '') return null;
    const number = Number(value);
    return Number.isFinite(number) ? number : null;
  }

  function stableTextHash(value) {
    let hash = 2166136261;
    for (let index = 0; index < value.length; index += 1) {
      hash ^= value.charCodeAt(index);
      hash = Math.imul(hash, 16777619);
    }
    return (hash >>> 0).toString(36);
  }

  function favoriteSnapshot(item) {
    if (!item || typeof item !== 'object') return null;
    const title = String(item.title || '').trim().slice(0, 240);
    const artist = String(item.artist || '').trim().slice(0, 240);
    if (!title || !artist) return null;
    const mbid = safeMbid(item.mbid);
    const spotifyId = /^[A-Za-z0-9]{10,64}$/.test(String(item.spotify_id || '')) ? String(item.spotify_id) : '';
    const youtubeId = /^[A-Za-z0-9_-]{11}$/.test(String(item.youtube_id || '')) ? String(item.youtube_id) : '';
    const itunesId = /^\d{1,24}$/.test(String(item.itunes_id || '')) ? String(item.itunes_id) : '';
    const deezerId = /^\d{1,24}$/.test(String(item.deezer_id || '')) ? String(item.deezer_id) : '';
    const key = mbid ? `mbid:${mbid.toLowerCase()}`
      : (spotifyId ? `spotify:${spotifyId}`
        : (youtubeId ? `youtube:${youtubeId}`
          : (deezerId ? `deezer:${deezerId}`
            : (itunesId ? `itunes:${itunesId}` : `track:${stableTextHash(`${title.toLowerCase()}\u0000${artist.toLowerCase()}`)}`))));
    const allowedSources = new Set(['Apple Music', 'MusicBrainz', 'Deezer', 'Deezer Radio', 'Spotify', 'YouTube', 'ListenBrainz']);
    const sources = Array.isArray(item.sources) ? [...new Set(item.sources.filter((source) => allowedSources.has(source)))] : [];
    const safeProvider = safeProviderUrl(item.provider_url);
    return {
      key, title, artist,
      release: String(item.release || '').trim().slice(0, 240),
      first_release_date: String(item.first_release_date || '').slice(0, 10),
      similarity: numericScore(item.similarity),
      source_count: Math.max(1, Math.min(100, Number(item.source_count) || 1)),
      via_artist: String(item.via_artist || '').trim().slice(0, 200),
      sources,
      mbid, spotify_id: spotifyId, youtube_id: youtubeId, deezer_id: deezerId, itunes_id: itunesId,
      provider_url: safeProvider,
      release_mbid: safeMbid(item.release_mbid),
      artwork_url: String(item.artwork_url || '').slice(0, 1000)
    };
  }

  function favoriteExactLink(item) {
    if (item.spotify_id) return `https://open.spotify.com/track/${encodeURIComponent(item.spotify_id)}`;
    if (item.youtube_id) return `https://www.youtube.com/watch?v=${encodeURIComponent(item.youtube_id)}`;
    if (item.deezer_id) return `https://www.deezer.com/track/${encodeURIComponent(item.deezer_id)}`;
    if (item.mbid) return `https://musicbrainz.org/recording/${encodeURIComponent(item.mbid)}`;
    return safeProviderUrl(item.provider_url);
  }

  function isFavorite(key) {
    return state.favorites.some((item) => item.key === key);
  }

  function syncFavoriteButtons() {
    document.querySelectorAll('.favorite-toggle[data-favorite-id]').forEach((button) => {
      const saved = isFavorite(button.dataset.favoriteId);
      button.classList.toggle('is-favorite', saved);
      button.setAttribute('aria-pressed', String(saved));
      button.setAttribute('aria-label', saved ? 'Убрать из избранного' : 'Добавить в избранное');
      button.title = saved ? 'Убрать из избранного' : 'Добавить в избранное';
      button.textContent = saved ? '♥' : '♡';
    });
  }

  function toggleFavorite(key) {
    const index = state.favorites.findIndex((item) => item.key === key);
    if (index >= 0) state.favorites.splice(index, 1);
    else {
      const candidate = state.favoriteCandidates.get(key);
      if (!candidate) return;
      state.favorites.unshift(candidate);
      state.favorites = state.favorites.slice(0, 100);
    }
    writeStoredArray(FAVORITES_STORAGE_KEY, state.favorites);
    renderPersonalLibrary();
    syncFavoriteButtons();
  }

  function searchUrls(title, artist) {
    const query = encodeURIComponent(`${title || ''} ${artist || ''}`.trim());
    return {
      'Apple Music': `https://music.apple.com/search?term=${query}`,
      'Spotify': `https://open.spotify.com/search/${query}`,
      'YouTube Music': `https://music.youtube.com/search?q=${query}`,
      'Яндекс Музыка': `https://music.yandex.ru/search?text=${query}`,
      'Deezer': `https://www.deezer.com/search/${query}`,
      'SoundCloud': `https://soundcloud.com/search/sounds?q=${query}`
    };
  }

  function listenPlatformUrl(platform, title, artist) {
    const label = LISTEN_PLATFORM_LABELS[platform];
    if (!label) return '';
    return searchUrls(title, artist)[label] || '';
  }

  function normalizeSearchText(value) {
    const source = String(value ?? '');
    const canonical = typeof source.normalize === 'function' ? source.normalize('NFC') : source;
    return canonical.replace(/[\u200B\uFEFF]/g, '').replace(/\s+/g, ' ').trim();
  }

  function onlineVibeProfile() {
    return {
      energy: Number(ui.onlineVibeEnergy.value),
      rhythm: Number(ui.onlineVibeRhythm.value),
      timbre: Number(ui.onlineVibeTimbre.value),
      harmony: Number(ui.onlineVibeHarmony.value),
      language: ui.onlineVibeLanguage.value
    };
  }

  function updateOnlineVibeOutputs() {
    const controls = [
      [ui.onlineVibeEnergy, ui.onlineVibeEnergyValue],
      [ui.onlineVibeRhythm, ui.onlineVibeRhythmValue],
      [ui.onlineVibeTimbre, ui.onlineVibeTimbreValue],
      [ui.onlineVibeHarmony, ui.onlineVibeHarmonyValue]
    ];
    controls.forEach(([input, output]) => {
      const value = Math.max(0, Math.min(100, Number(input.value) || 0));
      output.textContent = `${value}%`;
      input.setAttribute('aria-valuetext', `${value} из 100`);
    });
  }

  function setOnlineSearchMode(mode) {
    const vibeMode = mode === 'vibe';
    state.onlineSearchMode = vibeMode ? 'vibe' : 'track';
    ui.onlineSearchForm.hidden = vibeMode;
    ui.onlineVibeForm.hidden = !vibeMode;
    ui.onlineQueryTrackButton.classList.toggle('is-active', !vibeMode);
    ui.onlineQueryVibeButton.classList.toggle('is-active', vibeMode);
    ui.onlineQueryTrackButton.setAttribute('aria-pressed', String(!vibeMode));
    ui.onlineQueryVibeButton.setAttribute('aria-pressed', String(vibeMode));
    ui.providerActions.hidden = vibeMode;
    if (!vibeMode) ui.vibeErrorActions.hidden = true;
  }

  function syncSearchFieldControls() {
    ui.onlineSearchForm.querySelectorAll('[data-search-clear]').forEach((button) => {
      const input = $(button.dataset.searchClear);
      button.hidden = !input || !input.value.length;
      button.disabled = state.onlineBusy;
    });
  }

  function setOnlineSearchBusy(busy) {
    ui.onlineSearchForm.classList.toggle('is-busy', busy);
    ui.onlineSearchForm.setAttribute('aria-busy', String(busy));
    ui.onlineVibeForm.classList.toggle('is-busy', busy);
    ui.onlineVibeForm.setAttribute('aria-busy', String(busy));
    ui.onlineSearchButton.disabled = busy;
    ui.onlineVibeSearchButton.disabled = busy;
    ui.onlineVibeLanguage.disabled = busy;
    ui.onlineQueryTrackButton.disabled = busy;
    ui.onlineQueryVibeButton.disabled = busy;
    ui.onlineSearchButton.setAttribute('aria-busy', String(busy));
    ui.onlineVibeSearchButton.setAttribute('aria-busy', String(busy));
    ui.onlineTrack.readOnly = busy;
    ui.onlineArtist.readOnly = busy;
    ui.onlineVibeForm.querySelectorAll('input[type="range"]').forEach((input) => { input.disabled = busy; });
    ui.onlineSearchForm.querySelectorAll('[data-search-clear]').forEach((button) => { button.disabled = busy; });
    if (!busy) syncSearchFieldControls();
  }

  function providerTrackContext() {
    const inputTitle = normalizeSearchText(ui.onlineTrack.value);
    const inputArtist = normalizeSearchText(ui.onlineArtist.value);
    const query = state.onlineQuery;
    const current = state.currentRecommendationData;
    const queryArtist = query ? (query.displayArtist ?? query.artist) : '';
    const sameQuery = query && query.track === inputTitle && queryArtist === inputArtist;
    if (inputTitle && sameQuery && current?.matched) {
      return {
        title: String(current.matched.title || inputTitle).trim(),
        artist: String(current.matched.artist || inputArtist).trim(),
        mbid: safeMbid(current.matched.mbid),
        selectedVersion: true
      };
    }
    return { title: inputTitle, artist: inputArtist, mbid: '', selectedVersion: false };
  }

  function providerOpenUrl(platform, track) {
    if (platform === 'musicbrainz') {
      if (track.mbid) return `https://musicbrainz.org/recording/${encodeURIComponent(track.mbid)}`;
      if (!track.title) return 'https://musicbrainz.org/search?type=recording';
      const params = new URLSearchParams({ query: `${track.title} ${track.artist}`.trim(), type: 'recording' });
      return `https://musicbrainz.org/search?${params.toString()}`;
    }
    return listenPlatformUrl(platform, track.title, track.artist);
  }

  function syncProviderButtons() {
    if (!ui.providerStack) return;
    const track = providerTrackContext();
    const activePlatform = Object.prototype.hasOwnProperty.call(LISTEN_PLATFORM_LABELS, ui.listenPlatform.value)
      ? ui.listenPlatform.value : 'apple';
    const hasTrack = !!track.title;
    ui.providerStack.querySelectorAll('[data-listen-platform]').forEach((link) => {
      const platform = link.dataset.listenPlatform || '';
      const label = platform === 'musicbrainz' ? 'MusicBrainz' : LISTEN_PLATFORM_LABELS[platform];
      if (!label) return;
      link.classList.toggle('is-selected', platform === activePlatform);
      link.removeAttribute('aria-disabled');
      link.tabIndex = 0;
      link.setAttribute('aria-label', hasTrack
        ? `Открыть «${track.title}${track.artist ? ` — ${track.artist}` : ''}» на ${label}${platform === activePlatform ? '. Эта площадка выбрана для кнопок рекомендаций' : ''}`
        : `Открыть площадку ${label}`);
      link.title = hasTrack
        ? `Открыть ${track.title}${track.artist ? ` — ${track.artist}` : ''} на ${label}`
        : `Открыть поиск на ${label}`;
      link.href = providerOpenUrl(platform, track);
    });
    if (!hasTrack) {
      ui.providerStackHint.textContent = 'Площадка откроется вне предпросмотра; введи название, чтобы сразу искать трек.';
    } else if (track.selectedVersion) {
      ui.providerStackHint.textContent = `Поиск выбранной версии откроется вне предпросмотра: ${track.title}${track.artist ? ` — ${track.artist}` : ''}. Назад вернёшься кнопкой браузера.`;
    } else {
      ui.providerStackHint.textContent = `Поиск «${track.title}${track.artist ? ` — ${track.artist}` : ''}» откроется вне предпросмотра.`;
    }
  }

  function saveListenPlatformPreference() {
    try { window.localStorage.setItem(LISTEN_PLATFORM_STORAGE_KEY, ui.listenPlatform.value); } catch (_) {}
  }

  function loadListenPlatformPreference() {
    try {
      const saved = window.localStorage.getItem(LISTEN_PLATFORM_STORAGE_KEY);
      if (saved && Object.prototype.hasOwnProperty.call(LISTEN_PLATFORM_LABELS, saved)) ui.listenPlatform.value = saved;
    } catch (_) { /* The default platform remains available without storage. */ }
  }

  function syncListenButtons() {
    const platform = Object.prototype.hasOwnProperty.call(LISTEN_PLATFORM_LABELS, ui.listenPlatform.value)
      ? ui.listenPlatform.value : 'apple';
    const label = LISTEN_PLATFORM_LABELS[platform];
    document.querySelectorAll('.listen-recommended, .map-detail-listen').forEach((link) => {
      const title = link.dataset.listenTitle || '';
      const artist = link.dataset.listenArtist || '';
      link.href = listenPlatformUrl(platform, title, artist);
      link.textContent = `Открыть в ${label} ↗`;
    });
  }

  function csvCell(value) {
    let text = String(value ?? '');
    if (/^\s*[=+@-]/.test(text)) text = `'${text}`;
    return `"${text.replace(/"/g, '""')}"`;
  }

  function trackCsv(items) {
    const headers = ['Трек', 'Исполнитель', 'Альбом', 'Год', 'Оценка (относительная; если есть)', 'Источники', 'MusicBrainz', 'Apple Music', 'Spotify', 'YouTube Music', 'Яндекс Музыка', 'Deezer', 'SoundCloud'];
    const rows = [headers, ...items.map((item) => {
      const urls = searchUrls(item.title, item.artist);
      const match = safeMbid(item.mbid);
      const similarity = numericScore(item.similarity);
      const score = similarity !== null ? Math.round(similarity <= 1 ? similarity * 100 : similarity) : '';
      return [item.title, item.artist, item.release || '', String(item.first_release_date || '').slice(0, 4), score,
        Array.isArray(item.sources) && item.sources.length ? item.sources.join(' + ') : (item.via_artist ? 'MusicBrainz' : (match ? 'ListenBrainz' : '')),
        match ? `https://musicbrainz.org/recording/${encodeURIComponent(match)}` : '',
        urls['Apple Music'], urls.Spotify, urls['YouTube Music'], urls['Яндекс Музыка'], urls.Deezer, urls.SoundCloud];
    })];
    return `\uFEFF${rows.map((row) => row.map(csvCell).join(',')).join('\r\n')}`;
  }

  function downloadCsv(items, filename) {
    if (!Array.isArray(items) || !items.length) return false;
    const blob = new Blob([trackCsv(items)], { type: 'text/csv;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = filename;
    document.body.appendChild(link);
    link.click();
    link.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    return true;
  }

  async function copyCollection(items, heading) {
    if (!Array.isArray(items) || !items.length) return false;
    const lines = [heading, ''];
    items.forEach((item, index) => {
      const urls = searchUrls(item.title, item.artist);
      const sources = Array.isArray(item.sources) ? item.sources : [];
      const isDeezerRadio = sources.includes('Deezer Radio');
      const score = isDeezerRadio ? null : numericScore(item.similarity);
      const scoreText = score !== null ? ` · относительная оценка ${Math.round(score <= 1 ? score * 100 : score)}` : '';
      lines.push(`${index + 1}. ${item.title} — ${item.artist}${scoreText}`);
      if (sources.length) lines.push(`   Источник: ${sources.join(' + ')}`);
      if (item.release) lines.push(`   Альбом: ${item.release}`);
      lines.push(`   Apple Music: ${urls['Apple Music']}`);
      lines.push(`   Spotify: ${urls.Spotify}`);
      lines.push(`   YouTube Music: ${urls['YouTube Music']}`);
      lines.push('');
    });
    const text = lines.join('\n').trim();
    if (navigator.clipboard?.writeText) {
      try { await navigator.clipboard.writeText(text); return true; }
      catch (_) { /* Fall back when clipboard permission is denied. */ }
    }
    try {
      const textarea = document.createElement('textarea');
      textarea.value = text;
      textarea.style.position = 'fixed'; textarea.style.opacity = '0';
      document.body.appendChild(textarea); textarea.select();
      const copied = document.execCommand('copy'); textarea.remove();
      return !!copied;
    } catch (_) { return false; }
  }

  function showExportFeedback(message) {
    ui.exportFeedback.textContent = message;
    window.clearTimeout(state.exportMessageTimer);
    if (message) state.exportMessageTimer = window.setTimeout(() => { ui.exportFeedback.textContent = ''; }, 4500);
  }

  function rememberSearch(track, artist) {
    const key = `${track.trim().toLocaleLowerCase()}\u0000${artist.trim().toLocaleLowerCase()}`;
    state.searchHistory = [{ track: track.trim(), artist: artist.trim(), at: Date.now() },
      ...state.searchHistory.filter((item) => `${item.track.toLocaleLowerCase()}\u0000${item.artist.toLocaleLowerCase()}` !== key)].slice(0, 30);
    writeStoredArray(HISTORY_STORAGE_KEY, state.searchHistory);
    renderPersonalLibrary();
  }

  function loadPersonalLibrary() {
    state.listenedTracks = readStoredArray(LISTENED_STORAGE_KEY, 2000).filter((key) => typeof key === 'string' && key.length < 120);
    state.searchHistory = readStoredArray(HISTORY_STORAGE_KEY, 30).filter((item) => item && typeof item.track === 'string' && item.track.trim())
      .map((item) => ({ track: item.track.slice(0, 180), artist: String(item.artist || '').slice(0, 180), at: Number(item.at) || Date.now() }));
    const seen = new Set();
    state.favorites = readStoredArray(FAVORITES_STORAGE_KEY, 100).map(favoriteSnapshot).filter((item) => {
      if (!item || seen.has(item.key)) return false;
      seen.add(item.key); return true;
    });
  }

  function renderPersonalLibrary() {
    const total = state.searchHistory.length + state.favorites.length;
    ui.personalLibraryCount.textContent = String(total);
    ui.clearHistoryButton.disabled = state.searchHistory.length === 0;
    ui.clearFavoritesButton.disabled = state.favorites.length === 0;
    ui.downloadFavoritesButton.disabled = state.favorites.length === 0;
    ui.searchHistoryList.innerHTML = state.searchHistory.length ? state.searchHistory.map((item, index) => {
      let date = '';
      try { date = new Intl.DateTimeFormat('ru-RU', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' }).format(new Date(item.at)); } catch (_) {}
      return `<article class="history-item"><div class="history-copy"><strong title="${escapeHTML(item.track)}">${escapeHTML(item.track)}</strong><span>${escapeHTML(item.artist || 'Исполнитель не указан')} · ${escapeHTML(date)}</span></div><button class="history-repeat" type="button" data-history-index="${index}">Искать</button><button class="history-remove" type="button" data-history-index="${index}" aria-label="Удалить поиск" title="Удалить">×</button></article>`;
    }).join('') : '<p class="personal-empty">Здесь появятся успешные поиски.</p>';
    ui.favoritesList.innerHTML = state.favorites.length ? state.favorites.map((item) => {
      const exactUrl = favoriteExactLink(item);
      const provider = item.spotify_id ? 'Spotify' : (item.youtube_id ? 'YouTube' : (item.deezer_id ? 'Deezer' : (item.mbid ? 'MusicBrainz' : '')));
      const sourceText = item.sources.length ? item.sources.join(' + ') : provider;
      return `<article class="favorite-item"><div class="favorite-copy"><strong title="${escapeHTML(item.title)}">${escapeHTML(item.title)}</strong><span title="${escapeHTML(item.artist)}">${escapeHTML(item.artist)}</span><small>${escapeHTML(sourceText || 'Избранное')}${item.release ? ` · ${escapeHTML(item.release)}` : ''}</small></div><button class="favorite-remove" type="button" data-favorite-remove="${escapeHTML(item.key)}" aria-label="Убрать ${escapeHTML(item.title)} из избранного" title="Убрать">×</button>${platformSearchLinks(item.title, item.artist, 'favorite-links', exactUrl, provider ? `Открыть в ${provider}` : (item.mbid ? 'MusicBrainz' : ''))}</article>`;
    }).join('') : '<p class="personal-empty">Нажми ♡ у варианта или рекомендации, чтобы сохранить трек.</p>';
    ui.searchHistoryList.querySelectorAll('.history-repeat').forEach((button) => button.addEventListener('click', () => {
      const item = state.searchHistory[Number(button.dataset.historyIndex)];
      if (!item) return;
      ui.onlineTrack.value = item.track; ui.onlineArtist.value = item.artist; runOnlineSearch();
    }));
    ui.searchHistoryList.querySelectorAll('.history-remove').forEach((button) => button.addEventListener('click', () => {
      state.searchHistory.splice(Number(button.dataset.historyIndex), 1);
      writeStoredArray(HISTORY_STORAGE_KEY, state.searchHistory); renderPersonalLibrary();
    }));
    ui.favoritesList.querySelectorAll('[data-favorite-remove]').forEach((button) => button.addEventListener('click', () => {
      state.favorites = state.favorites.filter((item) => item.key !== button.dataset.favoriteRemove);
      writeStoredArray(FAVORITES_STORAGE_KEY, state.favorites); renderPersonalLibrary(); syncFavoriteButtons();
    }));
  }

  function rememberFavoriteCandidate(item) {
    const favorite = favoriteSnapshot(item);
    if (favorite) state.favoriteCandidates.set(favorite.key, favorite);
    return favorite;
  }

  function bindFavoriteButtons(container) {
    container.querySelectorAll('.favorite-toggle').forEach((button) => button.addEventListener('click', () => toggleFavorite(button.dataset.favoriteId)));
  }

  function recommendationMapRoute(item, mode) {
    if (mode === 'deezer_radio') return { kind: 'radio', source: 'Deezer Radio', label: 'Deezer Radio · по исполнителю' };
    if (String(item?.via_artist || '').trim()) return { kind: 'artist', source: 'MusicBrainz', label: 'MusicBrainz · через исполнителя' };
    return { kind: 'listenbrainz', source: 'ListenBrainz', label: 'ListenBrainz · трековая рекомендация' };
  }

  function relationshipExplanation(item, data, route) {
    if (route.kind === 'radio') {
      const artist = data.matched?.artist || data.input?.artist || 'исполнителя';
      return `Эта запись пришла из Deezer Radio по исполнителю «${artist}». Радио не является рекомендацией по сходству с выбранным треком.`;
    }
    if (route.kind === 'artist') {
      return `Путь через похожего исполнителя «${item.via_artist}» в MusicBrainz. Это связь по исполнителю, а не акустическая оценка.`;
    }
    const sourceCount = Math.max(1, Number(item.source_count) || 1);
    if (sourceCount > 1) return `Трек встретился в рекомендациях ListenBrainz для ${sourceCount} вариантов исходной записи.`;
    return 'Прямая трековая рекомендация ListenBrainz. Положение узла на карте не показывает силу сходства.';
  }

  function setRecommendationView(view) {
    const mapView = view === 'map';
    state.recommendationView = mapView ? 'map' : 'cards';
    ui.onlineResultsGrid.hidden = mapView;
    ui.relationshipMap.hidden = !mapView;
    ui.resultsViewCards.classList.toggle('is-active', !mapView);
    ui.resultsViewMap.classList.toggle('is-active', mapView);
    ui.resultsViewCards.setAttribute('aria-pressed', String(!mapView));
    ui.resultsViewMap.setAttribute('aria-pressed', String(mapView));
  }

  function renderRelationshipMapDetail(item, index, data) {
    if (!item) return;
    const mode = data.recommendation_mode || 'track';
    const route = recommendationMapRoute(item, mode);
    const title = item.title || 'Название неизвестно';
    const artist = item.artist || 'Исполнитель неизвестен';
    const release = [item.release, String(item.first_release_date || '').slice(0, 4)].filter(Boolean).join(' · ');
    const favorite = rememberFavoriteCandidate({
      ...item,
      sources: Array.isArray(item.sources) && item.sources.length ? item.sources : [route.source]
    });
    const saved = favorite ? isFavorite(favorite.key) : false;
    const activePlatform = Object.prototype.hasOwnProperty.call(LISTEN_PLATFORM_LABELS, ui.listenPlatform.value)
      ? ui.listenPlatform.value : 'apple';
    const favoriteButton = favorite
      ? `<button class="favorite-toggle relationship-detail-favorite ${saved ? 'is-favorite' : ''}" type="button" data-favorite-id="${escapeHTML(favorite.key)}" aria-pressed="${saved}" aria-label="${saved ? 'Убрать из избранного' : 'Добавить в избранное'}" title="${saved ? 'Убрать из избранного' : 'Добавить в избранное'}">${saved ? '♥' : '♡'}</button>`
      : '';
    ui.relationshipMapDetail.innerHTML = `
      <div class="relationship-detail-art">${coverArt(item.release_mbid, 'relationship-detail-cover', item.artwork_url || '')}</div>
      <div class="relationship-detail-copy">
        <span class="relationship-detail-kicker is-${route.kind}"><i aria-hidden="true"></i>УЗЕЛ ${String(index + 1).padStart(2, '0')} · ${escapeHTML(route.label)}</span>
        <strong title="${escapeHTML(title)}">${escapeHTML(title)}</strong>
        <span class="relationship-detail-meta">${escapeHTML(artist)}${release ? ` · ${escapeHTML(release)}` : ''}</span>
        <p>${escapeHTML(relationshipExplanation(item, data, route))}</p>
      </div>
      <div class="relationship-detail-actions">
        ${favoriteButton}
        <a class="map-detail-listen" href="${escapeHTML(listenPlatformUrl(activePlatform, title, artist))}" target="_top" rel="noreferrer" data-listen-title="${escapeHTML(title)}" data-listen-artist="${escapeHTML(artist)}">Открыть в ${escapeHTML(LISTEN_PLATFORM_LABELS[activePlatform])} ↗</a>
      </div>`;
    bindFavoriteButtons(ui.relationshipMapDetail);
    syncFavoriteButtons();
  }

  function setRelationshipMapNodePosition(index, x, y, mapBounds = null) {
    const node = ui.relationshipMapNodes.querySelector(`[data-map-result="${index}"]`);
    if (!node) return null;
    const bounds = mapBounds || ui.relationshipMapNodes.getBoundingClientRect();
    const width = bounds.width || 1000;
    const height = bounds.height || 600;
    const marginX = ((node.offsetWidth || 58) / 2 + 8) / width * 100;
    const marginY = ((node.offsetHeight || 58) / 2 + 8) / height * 100;
    const position = {
      x: Math.max(marginX, Math.min(100 - marginX, x)),
      y: Math.max(marginY, Math.min(100 - marginY, y))
    };
    node.style.setProperty('--node-x', `${position.x.toFixed(2)}%`);
    node.style.setProperty('--node-y', `${position.y.toFixed(2)}%`);
    const edge = ui.relationshipMapEdges.querySelector(`[data-map-edge="${index}"]`);
    if (edge) {
      edge.setAttribute('x2', (position.x * 10).toFixed(1));
      edge.setAttribute('y2', (position.y * 6).toFixed(1));
    }
    state.relationshipMapPositions[index] = position;
    return position;
  }

  function rotateRelationshipMapBy(deltaAngle, mapBounds = null) {
    if (!Number.isFinite(deltaAngle) || Math.abs(deltaAngle) < 0.00001) return;
    const bounds = mapBounds || ui.relationshipMapNodes.getBoundingClientRect();
    const orbitRadiusX = 38.5;
    const orbitRadiusY = 37.5;
    const nodes = [...ui.relationshipMapNodes.querySelectorAll('[data-map-result]')];
    nodes.forEach((node, index) => {
      const current = state.relationshipMapPositions[index];
      if (!current) return;
      const normalizedX = (current.x - 50) / orbitRadiusX;
      const normalizedY = (current.y - 50) / orbitRadiusY;
      const radius = Math.hypot(normalizedX, normalizedY);
      if (!radius) return;
      const angle = Math.atan2(normalizedY, normalizedX) + deltaAngle;
      setRelationshipMapNodePosition(
        index,
        50 + orbitRadiusX * radius * Math.cos(angle),
        50 + orbitRadiusY * radius * Math.sin(angle),
        bounds
      );
    });
    state.relationshipMapRotation = (state.relationshipMapRotation + deltaAngle) % (Math.PI * 2);
  }

  function announceRelationshipMapRotation() {
    const degrees = ((Math.round(state.relationshipMapRotation * 180 / Math.PI) % 360) + 360) % 360;
    ui.relationshipMapInteractionStatus.textContent = `Схема повёрнута. Текущий угол: ${degrees}°.`;
  }

  function rotateRelationshipMapByStep(direction) {
    const bounds = ui.relationshipMapNodes.getBoundingClientRect();
    if (!bounds.width || !bounds.height) return;
    rotateRelationshipMapBy(direction * Math.PI / 12, bounds);
    announceRelationshipMapRotation();
  }

  function bindRelationshipMapRotation() {
    ui.relationshipMapField.addEventListener('pointerdown', (event) => {
      if (event.target.closest?.('[data-map-result], .relationship-map-rotate-controls')) return;
      if (event.isPrimary === false || (event.pointerType === 'mouse' && event.button !== 0)) return;
      const mapBounds = ui.relationshipMapNodes.getBoundingClientRect();
      if (!mapBounds.width || !mapBounds.height) return;
      if (event.pointerType !== 'touch') event.preventDefault();

      const startX = event.clientX;
      const startY = event.clientY;
      const centerX = mapBounds.left + mapBounds.width / 2;
      const centerY = mapBounds.top + mapBounds.height / 2;
      const startRadius = Math.hypot(startX - centerX, startY - centerY);
      let angleMode = event.pointerType !== 'touch' && startRadius > 45;
      let lastAngle = angleMode ? Math.atan2(startY - centerY, startX - centerX) : 0;
      let lastX = startX;
      let moved = false;
      const pointerId = event.pointerId;

      const onMove = (moveEvent) => {
        if (moveEvent.pointerId !== pointerId) return;
        if (!moved && Math.hypot(moveEvent.clientX - startX, moveEvent.clientY - startY) < 3) return;
        moved = true;
        ui.relationshipMapField.classList.add('is-rotating');
        let deltaAngle;
        if (angleMode) {
          const distanceFromCenter = Math.hypot(moveEvent.clientX - centerX, moveEvent.clientY - centerY);
          if (distanceFromCenter <= 26) {
            angleMode = false;
            deltaAngle = (moveEvent.clientX - lastX) / mapBounds.width * Math.PI * 2;
          } else {
            const nextAngle = Math.atan2(moveEvent.clientY - centerY, moveEvent.clientX - centerX);
            deltaAngle = nextAngle - lastAngle;
            if (deltaAngle > Math.PI) deltaAngle -= Math.PI * 2;
            if (deltaAngle < -Math.PI) deltaAngle += Math.PI * 2;
            lastAngle = nextAngle;
          }
        } else {
          deltaAngle = (moveEvent.clientX - lastX) / mapBounds.width * Math.PI * 2;
        }
        lastX = moveEvent.clientX;
        rotateRelationshipMapBy(deltaAngle, mapBounds);
      };
      const finish = (endEvent) => {
        if (endEvent.pointerId !== pointerId) return;
        window.removeEventListener('pointermove', onMove);
        window.removeEventListener('pointerup', finish);
        window.removeEventListener('pointercancel', finish);
        ui.relationshipMapField.classList.remove('is-rotating');
        if (moved) announceRelationshipMapRotation();
      };

      try { ui.relationshipMapField.setPointerCapture(pointerId); } catch (_) {}
      window.addEventListener('pointermove', onMove);
      window.addEventListener('pointerup', finish);
      window.addEventListener('pointercancel', finish);
    });
  }

  function resetRelationshipMapLayout() {
    const nodes = [...ui.relationshipMapNodes.querySelectorAll('[data-map-result]')];
    if (!nodes.length) return;
    state.relationshipMapPositions = [];
    state.relationshipMapRotation = 0;
    ui.relationshipMapField.classList.remove('is-dragging', 'is-rotating');
    const mapBounds = ui.relationshipMapNodes.getBoundingClientRect();
    nodes.forEach((node, index) => {
      const angle = -Math.PI / 2 + (Math.PI * 2 * index / nodes.length);
      setRelationshipMapNodePosition(index, 50 + 38.5 * Math.cos(angle), 50 + 37.5 * Math.sin(angle), mapBounds);
      node.classList.remove('is-dragging');
    });
    ui.relationshipMapInteractionStatus.textContent = 'Исходная раскладка восстановлена.';
  }

  function bindRelationshipMapNodeInteractions(data, results) {
    ui.relationshipMapNodes.querySelectorAll('[data-map-result]').forEach((button) => {
      const index = Number(button.dataset.mapResult);
      const selectNode = () => {
        if (!Number.isInteger(index) || index < 0 || index >= results.length) return;
        state.relationshipMapSelection = index;
        ui.relationshipMapNodes.querySelectorAll('[data-map-result]').forEach((node) => {
          const selected = node === button;
          node.classList.toggle('is-selected', selected);
          node.setAttribute('aria-pressed', String(selected));
        });
        renderRelationshipMapDetail(results[index], index, data);
      };
      button.addEventListener('click', selectNode);
      button.addEventListener('focus', selectNode);
      button.addEventListener('pointerenter', (event) => {
        if (event.pointerType === 'mouse') selectNode();
      });
      button.addEventListener('keydown', (event) => {
        const step = event.shiftKey ? 28 : 12;
        const directions = {
          ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1]
        };
        const direction = directions[event.key];
        if (!direction) return;
        event.preventDefault();
        const bounds = ui.relationshipMapNodes.getBoundingClientRect();
        const current = state.relationshipMapPositions[index] || { x: 50, y: 50 };
        const position = setRelationshipMapNodePosition(
          index,
          current.x + direction[0] * step / (bounds.width || 1000) * 100,
          current.y + direction[1] * step / (bounds.height || 600) * 100
        );
        if (position) ui.relationshipMapInteractionStatus.textContent = `Узел ${String(index + 1).padStart(2, '0')} перемещён клавишами со стрелками.`;
      });
      button.addEventListener('pointerdown', (event) => {
        if (event.isPrimary === false || (event.pointerType === 'mouse' && event.button !== 0)) return;
        event.preventDefault();
        try { button.focus({ preventScroll: true }); } catch (_) { button.focus(); }
        selectNode();
        const startX = event.clientX;
        const startY = event.clientY;
        const nodeBounds = button.getBoundingClientRect();
        const grabOffsetX = startX - (nodeBounds.left + nodeBounds.width / 2);
        const grabOffsetY = startY - (nodeBounds.top + nodeBounds.height / 2);
        const pointerId = event.pointerId;
        let dragged = false;
        const onMove = (moveEvent) => {
          if (moveEvent.pointerId !== pointerId) return;
          if (!dragged && Math.hypot(moveEvent.clientX - startX, moveEvent.clientY - startY) < 3) return;
          dragged = true;
          button.classList.add('is-dragging');
          ui.relationshipMapField.classList.add('is-dragging');
          const fieldBounds = ui.relationshipMapNodes.getBoundingClientRect();
          if (!fieldBounds.width || !fieldBounds.height) return;
          const x = (moveEvent.clientX - fieldBounds.left - grabOffsetX) / fieldBounds.width * 100;
          const y = (moveEvent.clientY - fieldBounds.top - grabOffsetY) / fieldBounds.height * 100;
          setRelationshipMapNodePosition(index, x, y);
        };
        const finish = (endEvent) => {
          if (endEvent.pointerId !== pointerId) return;
          window.removeEventListener('pointermove', onMove);
          window.removeEventListener('pointerup', finish);
          window.removeEventListener('pointercancel', finish);
          button.classList.remove('is-dragging');
          if (![...ui.relationshipMapNodes.querySelectorAll('.is-dragging')].length) ui.relationshipMapField.classList.remove('is-dragging');
          if (dragged) ui.relationshipMapInteractionStatus.textContent = `Узел ${String(index + 1).padStart(2, '0')} перемещён.`;
        };
        try { button.setPointerCapture(pointerId); } catch (_) {}
        window.addEventListener('pointermove', onMove);
        window.addEventListener('pointerup', finish);
        window.addEventListener('pointercancel', finish);
      });
    });
  }

  function renderRelationshipMap(data, results) {
    const mode = data.recommendation_mode || 'track';
    const isRadio = mode === 'deezer_radio';
    const matched = data.matched || {};
    const matchedTitle = matched.title || data.input?.track || 'Выбранный трек';
    const matchedArtist = matched.artist || data.input?.artist || '';
    const count = results.length;
    const artistFallback = mode === 'artist';
    const mixedRecommendations = mode === 'mixed';
    const centerX = 500;
    const centerY = 300;
    const radiusX = 385;
    const radiusY = 225;
    const kinds = new Set();
    state.relationshipMapPositions = [];
    state.relationshipMapRotation = 0;
    ui.relationshipMapField.classList.remove('is-dragging', 'is-rotating');
    ui.relationshipMapInteractionStatus.textContent = 'Перетаскивай узлы или потяни пустое место, чтобы повернуть схему.';
    ui.relationshipMapField.classList.toggle('is-radio', isRadio);

    if (isRadio) {
      ui.relationshipMapHeading.textContent = 'Орбита Deezer Radio';
      ui.relationshipMapDescription.textContent = `В центре — радиостанция по исполнителю «${matchedArtist || matchedTitle}», а не выбранный трек.`;
      ui.relationshipMapFootnote.textContent = 'Узлы собраны из одного Deezer Radio по исполнителю. Это не рекомендации по сходству с выбранной записью.';
      ui.relationshipMapField.setAttribute('aria-label', `Орбита Deezer Radio по исполнителю ${matchedArtist || matchedTitle}; не карта сходства треков. Перетащи пустую область, чтобы повернуть схему.`);
      ui.relationshipMapNodes.setAttribute('aria-label', `Треки из Deezer Radio по исполнителю ${matchedArtist || matchedTitle}`);
      ui.relationshipMapCenter.innerHTML = `<div class="relationship-radio-hub"><span class="relationship-radio-icon" aria-hidden="true">◉</span><small>РАДИОИСТОЧНИК</small><strong>Deezer Radio</strong><span>по исполнителю</span></div>`;
    } else {
      ui.relationshipMapHeading.textContent = artistFallback
        ? 'Связи через похожих исполнителей'
        : (mixedRecommendations ? 'Пути к рекомендациям' : 'Соседи выбранного трека');
      ui.relationshipMapDescription.textContent = artistFallback
        ? 'Линии показывают связи через исполнителей в MusicBrainz, а не акустическое сходство.'
        : (mixedRecommendations
          ? 'Выбранная запись — в центре. Тип линии отмечает путь к рекомендации, а не силу сходства.'
          : 'Выбранная запись — в центре. Выдели узел, чтобы посмотреть трек и путь рекомендации.');
      ui.relationshipMapFootnote.textContent = 'Точки размещены для навигации, номер сохраняет порядок списка; расстояние не показывает меру сходства.';
      ui.relationshipMapField.setAttribute('aria-label', `Карта рекомендаций вокруг ${matchedTitle}${matchedArtist ? ` — ${matchedArtist}` : ''}. Перетащи пустую область, чтобы повернуть схему.`);
      ui.relationshipMapNodes.setAttribute('aria-label', `Рекомендованные треки для ${matchedTitle}`);
      ui.relationshipMapCenter.innerHTML = `<div class="relationship-seed-hub">${coverArt(matched.release_mbid, 'relationship-center-cover', matched.artwork_url || '')}<span class="relationship-center-copy"><small>ИСХОДНЫЙ ТРЕК</small><strong title="${escapeHTML(matchedTitle)}">${escapeHTML(matchedTitle)}</strong><span title="${escapeHTML(matchedArtist)}">${escapeHTML(matchedArtist)}</span></span></div>`;
    }

    const edgeMarkup = [];
    const nodeMarkup = results.map((item, index) => {
      const angle = -Math.PI / 2 + (Math.PI * 2 * index / count);
      const x = 50 + 38.5 * Math.cos(angle);
      const y = 50 + 37.5 * Math.sin(angle);
      const edgeX = centerX + radiusX * Math.cos(angle);
      const edgeY = centerY + radiusY * Math.sin(angle);
      const route = recommendationMapRoute(item, mode);
      kinds.add(route.kind);
      const title = item.title || 'Название неизвестно';
      const artist = item.artist || 'Исполнитель неизвестен';
      const routeText = route.kind === 'radio'
        ? 'из Deezer Radio по исполнителю'
        : (route.kind === 'artist' ? `через похожего исполнителя ${item.via_artist}` : 'из рекомендаций ListenBrainz');
      edgeMarkup.push(`<line class="relationship-map-edge is-${route.kind}" data-map-edge="${index}" x1="${centerX}" y1="${centerY}" x2="${edgeX.toFixed(1)}" y2="${edgeY.toFixed(1)}" style="--edge-delay:${index * 18}ms"></line>`);
      state.relationshipMapPositions.push({ x, y });
      return `<button class="relationship-map-node is-${route.kind}${index === 0 ? ' is-selected' : ''}" type="button" data-map-result="${index}" style="--node-x:${x.toFixed(2)}%;--node-y:${y.toFixed(2)}%;--node-delay:${index * 24}ms" aria-label="Узел ${index + 1} из ${count}: ${escapeHTML(title)} — ${escapeHTML(artist)}, ${escapeHTML(routeText)}. Перетащить узел или открыть подробности." aria-describedby="relationshipMapDragHint" aria-keyshortcuts="ArrowUp ArrowDown ArrowLeft ArrowRight" aria-pressed="${index === 0}" title="${escapeHTML(title)} — ${escapeHTML(artist)}"><span class="relationship-node-cover-wrap">${coverArt(item.release_mbid, 'relationship-node-cover', item.artwork_url || '')}</span><span class="relationship-node-number">${String(index + 1).padStart(2, '0')}</span></button>`;
    }).join('');

    ui.relationshipMapEdges.innerHTML = edgeMarkup.join('');
    ui.relationshipMapNodes.innerHTML = nodeMarkup;
    const legend = {
      listenbrainz: ['ListenBrainz', 'прямая трековая рекомендация'],
      artist: ['MusicBrainz', 'связь через исполнителя'],
      radio: ['Deezer Radio', 'общий радиоисточник по исполнителю']
    };
    ui.relationshipMapLegend.innerHTML = [...kinds].map((kind) => {
      const [name, hint] = legend[kind];
      return `<span class="relationship-legend-item is-${kind}"><i aria-hidden="true"></i><span><strong>${name}</strong><small>${hint}</small></span></span>`;
    }).join('');

    state.relationshipMapSelection = 0;
    bindRelationshipMapNodeInteractions(data, results);
    renderRelationshipMapDetail(results[0], 0, data);
  }

  function listenedKey(item) {
    return 'track:' + stableTextHash(`${normalizeSearchText(item.title).toLocaleLowerCase()}\u0000${normalizeSearchText(item.artist).toLocaleLowerCase()}`);
  }

  function resetVibeFilters() {
    ui.vibeResultGenre.value = '';
    ui.vibeResultYear.value = '';
    ui.vibeHideListened.checked = false;
  }

  function setupVibeResultFilters(results) {
    const genres = [...new Set(results.flatMap((item) => Array.isArray(item.vibe_genres) ? item.vibe_genres : (item.vibe_genre ? [item.vibe_genre] : [])))].filter(Boolean).sort();
    const years = [...new Set(results.map((item) => /^\d{4}/.exec(String(item.first_release_date || ''))?.[0]).filter(Boolean))].sort().reverse();
    ui.vibeResultGenre.innerHTML = '<option value="">Все жанры</option>' + genres.map((genre) => `<option value="${escapeHTML(genre)}">${escapeHTML(genre)}</option>`).join('') + '<option value="unknown">Жанр не указан</option>';
    ui.vibeResultYear.innerHTML = '<option value="">Все годы</option>' + years.map((year) => `<option value="${year}">${year}</option>`).join('') + '<option value="unknown">Год неизвестен</option>';
    resetVibeFilters();
  }

  function filterVibeResults(results) {
    return results.filter((item) => {
      const genres = (Array.isArray(item.vibe_genres) ? item.vibe_genres : [item.vibe_genre]).filter(Boolean);
      const year = /^\d{4}/.exec(String(item.first_release_date || ''))?.[0] || 'unknown';
      return (!ui.vibeResultGenre.value || genres.includes(ui.vibeResultGenre.value) || (ui.vibeResultGenre.value === 'unknown' && !genres.length)) &&
        (!ui.vibeResultYear.value || ui.vibeResultYear.value === year) &&
        (!ui.vibeHideListened.checked || !state.listenedTracks.includes(listenedKey(item)));
    });
  }

  function renderOnlineResults(data, preserveVibeFilters = false) {
    state.favoriteCandidates.clear();
    const matched = data.matched || {};
    const deezerRadioFallback = data.recommendation_mode === 'deezer_radio';
    const vibeSearch = data.recommendation_mode === 'vibe_search';
    const matchedTitle = matched.title || data.input?.track || '';
    const matchedArtist = matched.artist || data.input?.artist || '';
    const matchUrl = safeExternalId(matched.mbid)
      ? `https://musicbrainz.org/recording/${encodeURIComponent(safeExternalId(matched.mbid))}`
      : '';
    const matchRelease = matched.release ? ` · ${escapeHTML(matched.release)}` : '';
    const seedHeading = deezerRadioFallback ? 'Выбранная запись' : (vibeSearch ? 'Профиль звучания' : 'Ищу похожие на');
    const matchProvenance = deezerRadioFallback
      ? 'Резервный источник: Deezer Radio по выбранному исполнителю'
      : (vibeSearch ? (data.language_cache_fallback ? 'Резервная подборка по сохранённым данным MusicBrainz' : (data.language_playlist_fallback ? 'Резервный поиск в открытом плейлисте Deezer по языку и жанру' : 'Поиск без названия: приблизительное сопоставление с жанровыми чартами Deezer')) : 'Исходная запись уточнена в MusicBrainz');
    ui.seedMatch.innerHTML = `${coverArt(matched.release_mbid, 'seed-cover')}<span class="seed-copy"><strong>${seedHeading}: ${escapeHTML(matchedTitle)} — ${escapeHTML(matchedArtist)}</strong><span>${escapeHTML(matchProvenance)}${matchRelease}</span></span>${matchUrl ? `<a class="seed-link" href="${matchUrl}" target="_top" rel="noreferrer">Запись ↗</a>` : ''}`;

    const originalResults = Array.isArray(data.results) ? data.results : [];
    if (!preserveVibeFilters) {
      state.currentResultsRaw = data;
      setupVibeResultFilters(originalResults);
    }
    ui.vibeResultFilters.hidden = originalResults.length === 0;
    ui.retryMusicBrainzResult.hidden = !vibeSearch || !data.language_cache_fallback;
    const results = filterVibeResults(originalResults);
    state.currentRecommendationData = { matched, results, input: data.input || {}, recommendation_mode: data.recommendation_mode || 'track' };
    syncProviderButtons();
    ui.recommendationActions.hidden = results.length === 0;
    ui.exportFeedback.textContent = '';
    const artistFallback = data.recommendation_mode === 'artist';
    const mixedRecommendations = data.recommendation_mode === 'mixed';
    ui.onlineResultsHeading.textContent = vibeSearch ? 'Подборка по звучанию' : (deezerRadioFallback ? 'Резервная подборка Deezer Radio' : (artistFallback ? 'Треки похожих исполнителей' : (mixedRecommendations ? 'Похожие треки и исполнители' : 'Попробуй эти треки')));
    ui.onlineResultsNote.innerHTML = vibeSearch
      ? (data.language_cache_fallback
        ? `<span>ⓘ</span> ${data.language_cache_reason === 'requested' ? 'Открыта сохранённая резервная подборка.' : 'MusicBrainz сейчас недоступен; показана резервная подборка.'} Данные о языке текста сохранены на ${escapeHTML(data.language_cache_verified_as_of || 'дату последней проверки')}; живой проверки сейчас не было. Треки расположены по приблизительной близости жанра к профилю — это не анализ аудио.`
        : data.language_playlist_fallback
        ? `<span>ⓘ</span> В первых треках жанровых чартов подтверждений языка не нашлось. Дополнительно проверен открытый плейлист Deezer, найденный по языку и жанру ${escapeHTML(data.language_playlist_genre || '')}; его название не гарантирует соответствие каждого трека звуковому профилю. Это не анализ аудио.`
        : `<span>ⓘ</span> Это не точное акустическое сходство: профиль сопоставлен с жанрами, затем показаны треки из чартов Deezer${Array.isArray(data.vibe_genres) && data.vibe_genres.length ? ` (${escapeHTML(data.vibe_genres.join(', '))})` : ''}. Порядок внутри подборки ориентировочный; незапрошенные ремастеры исключены.`)
      : (deezerRadioFallback
        ? '<span>ⓘ</span> Прямые рекомендации ListenBrainz получить не удалось. Это резервная радиостанция Deezer по исполнителю выбранной записи; она помечена отдельно и не является рекомендациями по выбранному треку.'
        : (artistFallback
          ? '<span>ⓘ</span> Мало прямых рекомендаций, поэтому показаны записи похожих исполнителей из MusicBrainz. Оценка ориентировочная; обложки берутся из Cover Art Archive, а при их отсутствии показан значок.'
          : (mixedRecommendations
            ? '<span>ⓘ</span> Сначала идут прямые рекомендации, затем — записи похожих исполнителей. Оценки относительные, не акустический анализ и не вероятность. Обложки — из Cover Art Archive.'
            : '<span>ⓘ</span> Здесь только прямые трековые рекомендации ListenBrainz: слабые совпадения и дубликаты версий убраны, подборка по похожему исполнителю не подмешивается. Номер показывает место в списке — это не процент и не акустический анализ.')));
    if (vibeSearch && data.lyric_language_label) {
      ui.onlineResultsNote.innerHTML += ` <span class="search-scope-note">Язык текста: ${escapeHTML(data.lyric_language_label)}. Для записей найдены связанные произведения с этим языком в MusicBrainz; каталог пополняется сообществом и может содержать ошибки.${data.language_cache_fallback ? ' Резервный список ограничен и может устареть.' : ' Проверяется не более 8 треков из каждого источника, поэтому список может быть неполным.'}</span>`;
    }
    if (vibeSearch && Array.isArray(data.provider_warnings) && data.provider_warnings.length) {
      ui.onlineResultsNote.innerHTML += ' <span class="search-scope-note">Часть выбранных жанровых чартов временно не ответила; подборка может быть неполной.</span>';
    }
    if (state.onlineQuery?.titleOnly) {
      ui.onlineResultsNote.innerHTML += ' <span class="search-scope-note">Исходную запись искали только по названию; исполнитель не учитывался.</span>';
    }
    ui.onlineResultCount.textContent = results.length ? `${results.length} ${results.length === 1 ? 'трек' : (results.length < 5 ? 'трека' : 'треков')}` : 'Нет совпадений';
    if (!results.length) {
      ui.resultsViewToolbar.hidden = true;
      ui.onlineResultsGrid.hidden = false;
      ui.relationshipMap.hidden = true;
      const filteredOut = originalResults.length > 0;
      const emptyMessage = filteredOut ? 'Ни один трек не соответствует фильтрам. Сбрось фильтры или покажи прослушанные.' : (data.message || (vibeSearch ? 'Не удалось подобрать треки по этому профилю. Попробуй изменить значения ползунков.' : 'Для этой композиции пока не нашлось похожих записей. Попробуй уточнить имя исполнителя или вариант названия.'));
      const actions = filteredOut ? '<div class="vibe-empty-actions"><button type="button" class="quiet-button" data-vibe-action="reset-filters">Сбросить фильтры</button></div>' : (vibeSearch ? `<div class="vibe-empty-actions"><button type="button" class="quiet-button" data-vibe-action="adjust">Изменить профиль</button>${data.input?.language ? '<button type="button" class="quiet-button" data-vibe-action="any-language">Искать на любом языке</button><button type="button" class="quiet-button" data-vibe-action="saved">Открыть резервную подборку</button>' : ''}</div>` : platformSearchLinks(matchedTitle, matchedArtist, 'online-empty-links'));
      ui.onlineResultsGrid.innerHTML = `<div class="online-empty"><div>${escapeHTML(emptyMessage)}</div>${actions}</div>`;
      ui.onlineResults.hidden = false;
      return;
    }

    ui.onlineResultsGrid.innerHTML = results.map((item, index) => {
      const title = item.title || 'Название неизвестно';
      const artist = item.artist || 'Исполнитель неизвестен';
      const release = item.release ? escapeHTML(item.release) : 'Альбом не указан';
      const mbid = safeExternalId(item.mbid);
      const musicbrainzUrl = mbid ? `https://musicbrainz.org/recording/${encodeURIComponent(mbid)}` : '';
      const sourceCount = Number(item.source_count || 1);
      const vibeGenreText = Array.isArray(item.vibe_genres) && item.vibe_genres.length ? item.vibe_genres.join(', ') : (item.vibe_genre || 'жанровый чарт');
      const reason = vibeSearch
        ? ` · жанр: ${vibeGenreText}`
        : (deezerRadioFallback
          ? ' · Deezer Radio'
          : (item.via_artist
            ? ` · похожий исполнитель: ${item.via_artist}`
            : (sourceCount > 1 ? ` · найдено в списках для ${sourceCount} вариантов исходной записи` : '')));
      const why = vibeSearch
        ? (data.language_cache_fallback ? `Трек из сохранённой подборки с указанным жанром «${vibeGenreText}». Близость жанра к профилю приблизительная, живой проверки языка и анализа аудио не было.` : (data.language_playlist_fallback ? `Трек из открытого плейлиста Deezer, найденного по языку и жанру «${vibeGenreText}». Принадлежность к плейлисту не гарантирует сходства звучания.` : `Трек взят из жанрового чарта Deezer («${vibeGenreText}»), выбранного по твоему профилю. Это приблизительное жанровое сопоставление, не анализ аудиосигнала трека.`))
        : (deezerRadioFallback
          ? `Запасной трек из Deezer Radio для исполнителя «${matchedArtist}». Радио строится по исполнителю, а не по сходству с выбранным треком.`
          : (item.via_artist
            ? `Рекомендация добавлена через похожего исполнителя «${item.via_artist}» из MusicBrainz; это связь по исполнителю, а не акустическое сравнение.`
            : (sourceCount > 1
              ? `Трек встречается в рекомендациях ListenBrainz для ${sourceCount} вариантов исходной записи.`
              : 'Трек появился в прямом списке ListenBrainz для выбранной композиции. Позиция — относительный порядок, не вероятность идеального совпадения.')));
      const sourceFallback = vibeSearch ? 'Deezer' : (deezerRadioFallback ? 'Deezer Radio' : (item.via_artist ? 'MusicBrainz' : 'ListenBrainz'));
      const favorite = rememberFavoriteCandidate({ ...item, sources: Array.isArray(item.sources) ? item.sources : [sourceFallback] });
      const favoriteButton = favorite ? `<button class="favorite-toggle result-favorite ${isFavorite(favorite.key) ? 'is-favorite' : ''}" type="button" data-favorite-id="${escapeHTML(favorite.key)}" aria-pressed="${isFavorite(favorite.key)}" aria-label="${isFavorite(favorite.key) ? 'Убрать из избранного' : 'Добавить в избранное'}" title="Добавить в избранное">${isFavorite(favorite.key) ? '♥' : '♡'}</button>` : '';
      const activePlatform = Object.prototype.hasOwnProperty.call(LISTEN_PLATFORM_LABELS, ui.listenPlatform.value) ? ui.listenPlatform.value : 'apple';
      const listenButton = `<a class="listen-recommended" href="${escapeHTML(listenPlatformUrl(activePlatform, title, artist))}" target="_top" rel="noreferrer" data-listen-title="${escapeHTML(title)}" data-listen-artist="${escapeHTML(artist)}">Открыть в ${escapeHTML(LISTEN_PLATFORM_LABELS[activePlatform])} ↗</a>`;
      const workId = safeMbid(item.language_work_mbid);
      const checkedDate = String(item.language_checked_at || item.verified_as_of || '').slice(0, 10);
      const languageNote = item.lyric_language ? `язык: ${data.language_cache_fallback ? 'сохранённые данные MusicBrainz' : 'проверен по MusicBrainz'}${checkedDate ? ` · ${escapeHTML(checkedDate)}` : ''}${workId ? ` · <a href="https://musicbrainz.org/work/${encodeURIComponent(workId)}" target="_top" rel="noreferrer">источник ↗</a>` : ''}` : 'язык не проверялся';
      const sourceLabel = vibeSearch ? (data.language_cache_fallback ? 'сохранённая подборка Deezer' : (data.language_playlist_fallback ? 'открытый плейлист Deezer' : 'жанровый чарт Deezer')) : (Array.isArray(item.sources) && item.sources.length ? item.sources.join(' + ') : sourceFallback);
      const year = /^\d{4}/.exec(String(item.first_release_date || ''))?.[0];
      const markKey = listenedKey(item);
      const marked = state.listenedTracks.includes(markKey);
      return `<article class="online-result-card">
        <div class="online-result-main">${coverArt(item.release_mbid, 'online-cover', item.artwork_url || '')}<span class="online-track-copy"><span class="online-track-title" title="${escapeHTML(title)}">${escapeHTML(title)}</span><span class="online-track-artist" title="${escapeHTML(artist)}">${escapeHTML(artist)}</span></span><span class="online-score">№${index + 1}<small>РАНГ</small></span>${favoriteButton}</div>
        <p class="online-release" title="${release}${escapeHTML(reason)}">${release}${escapeHTML(reason)}${year ? ` · ${year}` : ''}</p>
        <p class="track-provenance">Источник трека: ${escapeHTML(sourceLabel)}${vibeSearch ? ` · ${languageNote}` : ''}</p>
        ${listenButton}
        <button type="button" class="vibe-listened-toggle" data-listened-key="${escapeHTML(markKey)}" aria-pressed="${marked}">${marked ? '✓ Прослушано — отменить' : 'Отметить прослушанным'}</button>
        <details class="recommendation-why"><summary>Почему в списке?</summary><p>${escapeHTML(why)}</p></details>
        ${platformSearchLinks(title, artist)}${musicbrainzUrl ? `<div class="online-links"><a class="platform-link" href="${musicbrainzUrl}" target="_top" rel="noreferrer">MusicBrainz <span class="external-arrow">↗</span></a></div>` : ''}
      </article>`;
    }).join('');
    state.relationshipMapSelection = 0;
    ui.onlineResults.hidden = false;
    if (vibeSearch) {
      ui.resultsViewToolbar.hidden = true;
      ui.onlineResultsGrid.hidden = false;
      ui.relationshipMap.hidden = true;
    } else {
      ui.resultsViewToolbar.hidden = false;
      renderRelationshipMap(data, results);
      setRecommendationView(state.recommendationView);
    }
    syncListenButtons();
    bindFavoriteButtons(ui.onlineResultsGrid);
    syncFavoriteButtons();
  }

  function variantTags(item) {
    const text = `${item.title || ''} ${item.release || ''}`;
    const tags = [];
    if (/\b(live|concert|unplugged|live at)\b|концерт|жив(?:ой|ое|ая|ые)\s+запис/i.test(text)) tags.push('Live');
    if (/\bremaster(?:ed)?\b|ремастер/i.test(text)) tags.push('Remaster');
    if (/\bremix(?:ed)?\b|\b(?:club|dance) mix\b|ремикс/i.test(text)) tags.push('Remix');
    if (/\bcover(?: version)?\b|\btribute\b|кавер|трибьют/i.test(text)) tags.push('Cover');
    if (/\binstrumental\b|инструментал/i.test(text)) tags.push('Instrumental');
    if (/\bkaraoke\b|караоке/i.test(text)) tags.push('Karaoke');
    return tags;
  }

  function matchPassesVersionFilter(item, filter) {
    if (filter === 'all') return true;
    const tags = variantTags(item);
    if (filter === 'main') return !tags.some((tag) => ['Live', 'Remix', 'Cover', 'Instrumental', 'Karaoke'].includes(tag));
    if (filter === 'live') return tags.includes('Live');
    if (filter === 'remaster') return tags.includes('Remaster');
    if (filter === 'remix') return tags.includes('Remix');
    if (filter === 'cover') return tags.includes('Cover');
    if (filter === 'instrumental') return tags.includes('Instrumental') || tags.includes('Karaoke');
    return true;
  }

  function renderFilteredMatchOptions() {
    const total = state.matchOptions.length;
    const filter = ui.versionFilter.value || 'all';
    const sort = ui.matchSort.value || 'relevance';
    const filtered = state.matchOptions.map((item, index) => ({ item, index }))
      .filter(({ item }) => matchPassesVersionFilter(item, filter));
    if (sort === 'year_new' || sort === 'year_old') {
      filtered.sort((a, b) => {
        const yearA = Number(String(a.item.first_release_date || '').slice(0, 4)) || -1;
        const yearB = Number(String(b.item.first_release_date || '').slice(0, 4)) || -1;
        if (yearA < 0 && yearB >= 0) return 1;
        if (yearB < 0 && yearA >= 0) return -1;
        return sort === 'year_new' ? yearB - yearA || a.index - b.index : yearA - yearB || a.index - b.index;
      });
    } else if (sort === 'sources') {
      filtered.sort((a, b) => (b.item.sources?.length || 0) - (a.item.sources?.length || 0) || a.index - b.index);
    } else if (sort === 'title') {
      filtered.sort((a, b) => String(a.item.title || '').localeCompare(String(b.item.title || ''), 'ru', { sensitivity: 'base' }) || a.index - b.index);
    }
    const plural = filtered.length === 1 ? 'вариант' : (filtered.length > 1 && filtered.length < 5 ? 'варианта' : 'вариантов');
    ui.onlineMatchCount.textContent = `${filtered.length} ${plural}${filtered.length !== total ? ` из ${total}` : ''}`;
    state.favoriteCandidates.clear();
    if (!filtered.length) {
      ui.onlineMatchesGrid.innerHTML = `<div class="online-empty">По этому фильтру записей нет. Выбери «Все версии» или другой тип версии.</div>`;
      return;
    }
    ui.onlineMatchesGrid.innerHTML = filtered.map(({ item, index }, visibleIndex) => {
      const mbid = safeExternalId(item.mbid);
      const validMbid = /^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$/i.test(mbid);
      const type = validMbid ? 'recording' : (item.deezer_id ? 'deezer' : (item.spotify_id ? 'spotify' : (item.youtube_id ? 'youtube' : (item.itunes_id ? 'itunes' : 'recording'))));
      const id = type === 'recording' ? mbid : (type === 'itunes' ? String(item.itunes_id).replace(/\D/g, '') : String(item[`${type}_id`] || ''));
      const validId = type === 'recording'
        ? validMbid
        : (type === 'itunes' || type === 'deezer' ? /^\d+$/.test(id) : (type === 'youtube' ? /^[A-Za-z0-9_-]{11}$/.test(id) : /^[A-Za-z0-9]{10,64}$/.test(id)));
      const selectionKey = `${type}:${id}`;
      const title = item.title || 'Название неизвестно';
      const artist = item.artist || 'Исполнитель неизвестен';
      const release = item.release || 'Альбом не указан';
      const date = item.first_release_date ? ` · ${String(item.first_release_date).slice(0, 4)}` : '';
      const sourceNames = Array.isArray(item.sources) && item.sources.length ? item.sources : (type === 'itunes' ? ['Apple Music'] : (type === 'deezer' ? ['Deezer'] : ['MusicBrainz']));
      const sources = sourceNames.join(' + ');
      const exactProvider = sourceNames.find((name) => name === 'Deezer' || name === 'Spotify' || name === 'YouTube') || '';
      const exactProviderUrl = safeProviderUrl(item.provider_url);
      const tags = variantTags(item);
      const favorite = rememberFavoriteCandidate(item);
      const saved = favorite ? isFavorite(favorite.key) : false;
      const favoriteButton = favorite ? `<button class="favorite-toggle match-favorite ${saved ? 'is-favorite' : ''}" type="button" data-favorite-id="${escapeHTML(favorite.key)}" aria-pressed="${saved}" aria-label="${saved ? 'Убрать из избранного' : 'Добавить в избранное'}" title="${saved ? 'Убрать из избранного' : 'Добавить в избранное'}">${saved ? '♥' : '♡'}</button>` : '';
      const versionLabel = tags.length ? `<small class="match-version-label">${escapeHTML(tags.join(' · '))}</small>` : '';
      return `<article class="match-option-card" data-match-id="${escapeHTML(selectionKey)}" style="--match-index:${visibleIndex}">
        ${coverArt(item.release_mbid, 'match-option-cover', item.artwork_url)}
        <div class="match-option-copy"><strong title="${escapeHTML(title)}">${escapeHTML(title)}</strong><span title="${escapeHTML(artist)}">${escapeHTML(artist)}</span><small title="${escapeHTML(release)}">${escapeHTML(release)}${escapeHTML(date)}</small>${versionLabel}<small class="match-source-label">Источник: ${escapeHTML(sources)}</small></div>
        ${favoriteButton}
        ${platformSearchLinks(title, artist, 'match-platform-links', exactProviderUrl, exactProvider ? `Открыть в ${exactProvider}` : '')}
        <button class="match-select-button" type="button" data-selection-id="${escapeHTML(id)}" data-selection-type="${type}" ${validId ? '' : 'disabled'}>Выбрать <span aria-hidden="true">↗</span></button>
      </article>`;
    }).join('');
    ui.onlineMatchesGrid.querySelectorAll('.match-select-button').forEach((button) => {
      button.addEventListener('click', () => runRecommendationSearch(button.dataset.selectionId, button.dataset.selectionType));
    });
    bindFavoriteButtons(ui.onlineMatchesGrid);
  }

  function renderMatchOptions(data) {
    const matches = Array.isArray(data.matches) ? data.matches : [];
    state.matchOptions = matches;
    state.currentRecommendationData = null;
    syncProviderButtons();
    ui.versionFilter.value = 'all';
    ui.matchSort.value = 'relevance';
    const catalogues = (Array.isArray(data.providers) ? data.providers : []).filter((name) => name !== 'Cover Art Archive');
    const missingSources = Array.isArray(data.unconfigured_sources) ? data.unconfigured_sources : [];
    const sourceNote = catalogues.length ? `Каталоги в этом поиске: ${catalogues.join(', ')}.` : 'Идёт поиск по музыкальным каталогам.';
    const setupNote = missingSources.length
      ? ` Прямые результаты ${missingSources.join(' и ')} включатся после добавления API-ключей в локальный .env; ссылки на площадки уже доступны.`
      : '';
    const warningNote = Array.isArray(data.provider_warnings) && data.provider_warnings.length
      ? ' Часть источников временно не ответила, поэтому список может быть неполным.'
      : '';
    const queryWarningNote = data.query_warning ? ` ⚠ ${data.query_warning}` : '';
    const queryScopeNote = state.onlineQuery?.titleOnly ? ' Поиск выполнен только по названию; исполнитель не учитывался.' : '';
    ui.onlineMatchInstructions.textContent = `${sourceNote}${setupNote}${warningNote}${queryWarningNote}${queryScopeNote} Выбери запись или открой поиск на нужной площадке.`;
    ui.onlineMatches.hidden = false;
    ui.onlineResults.hidden = true;
    if (!matches.length) {
      const emptyMessage = data.message || 'Не нашлось достаточно точных совпадений. Уточни запрос или открой поиск на нужной площадке.';
      const retryTitleOnly = state.onlineQuery?.artist && !state.onlineQuery.titleOnly
        ? `<button class="title-only-retry" type="button" data-search-title-only><span class="title-only-retry-icon" aria-hidden="true">↻</span><span><strong>Попробовать только по названию</strong><small>Искать без исполнителя «${escapeHTML(state.onlineQuery.artist)}»</small></span><span class="title-only-retry-arrow" aria-hidden="true">↗</span></button>`
        : '';
      ui.onlineMatchCount.textContent = 'Нет точных совпадений';
      ui.onlineMatchInstructions.textContent = `${sourceNote}${warningNote} Каталоги не нашли запись с достаточно похожим названием.${retryTitleOnly ? ' Можно повторить поиск, не учитывая исполнителя.' : ''}`;
      ui.onlineMatchesGrid.innerHTML = `<div class="online-empty"><div>${escapeHTML(emptyMessage)}</div>${retryTitleOnly}${platformSearchLinks(ui.onlineTrack.value.trim(), ui.onlineArtist.value.trim(), 'online-empty-links')}</div>`;
      return;
    }
    renderFilteredMatchOptions();
  }

  async function fetchWithTimeout(url, options = {}, timeoutMs = 25000) {
    if (typeof AbortController === 'undefined') return fetch(url, options);
    const controller = new AbortController();
    const timer = window.setTimeout(() => controller.abort(), timeoutMs);
    try {
      return await fetch(url, { ...options, signal: controller.signal });
    } finally {
      window.clearTimeout(timer);
    }
  }

  async function readSearchApi(response) {
    const contentType = (response.headers.get('content-type') || '').toLowerCase();
    if (!contentType.includes('application/json')) {
      throw new Error('Эта копия страницы не подключена к API поиска. Открой Live Preview Sonar; локально запусти python3 server.py и перейди на http://localhost:4173.');
    }
    let data;
    try { data = await response.json(); }
    catch (_) { throw new Error('API поиска вернул повреждённый JSON. Проверь сервер и попробуй ещё раз.'); }
    if (!response.ok || !data.ok) {
      const details = typeof data.error === 'string' && data.error.trim() ? data.error : '';
      if (details) throw new Error(details);
      throw new Error(`Сервер поиска вернул ответ HTTP ${response.status} без данных Сонар. Обнови Live Preview или перезапусти приложение и повтори поиск.`);
    }
    return data;
  }

  function showOnlineError(error) {
    let message = error.message || 'Не удалось выполнить онлайн-поиск.';
    if (error?.name === 'AbortError') {
      message = 'Поиск занял слишком много времени и был остановлен. Проверь подключение и нажми «Найти запись» ещё раз.';
    } else if (/musicbrainz/i.test(message) && /(timed out|timeout|handshake operation timed out)/i.test(message)) {
      message = 'MusicBrainz не ответил вовремя. Список вариантов сохранён — нажми «Повторить» через несколько секунд или выбери другую запись.';
    } else if (message.includes('Failed to fetch') || message.includes('NetworkError')) {
      message = 'Не удалось связаться с API. Открой Live Preview Sonar или запусти python3 server.py; также проверь подключение к интернету.';
    }
    ui.onlineError.textContent = message;
    ui.onlineError.hidden = false;
    ui.vibeErrorActions.hidden = !(state.onlineSearchMode === 'vibe' && /musicbrainz/i.test(message));
  }

  async function runApiStatusCheck() {
    if (window.location.protocol === 'file:') {
      ui.apiStatusPanel.hidden = false;
      ui.apiStatusPanel.innerHTML = '<p class="api-status-error">Проверка API доступна в Live Preview или при запуске python3 server.py.</p>';
      return;
    }
    ui.checkApiButton.disabled = true;
    ui.checkApiButton.innerHTML = '<span aria-hidden="true">◌</span> Проверяю…';
    ui.apiStatusSummary.textContent = 'Проверяю каталоги и локальные настройки. Ключи не передаются в браузер.';
    ui.apiStatusPanel.hidden = false;
    ui.apiStatusPanel.innerHTML = '<p class="personal-empty">Проверка выполняется…</p>';
    try {
      const response = await fetchWithTimeout('/api/status', { headers: { Accept: 'application/json', 'X-Sonar-Client': 'sonar-ui-v1' } }, 30000);
      const contentType = (response.headers.get('content-type') || '').toLowerCase();
      if (!contentType.includes('application/json')) throw new Error('Сервер проверки недоступен. Перезапусти server.py.');
      const data = await response.json();
      if (!response.ok || !data.ok) throw new Error(data.error || 'Не удалось проверить подключения.');
      const statusText = { ok: 'Работает', error: 'Ошибка', unconfigured: 'Не настроен', incomplete: 'Не завершена настройка' };
      const sources = Array.isArray(data.sources) ? data.sources : [];
      ui.apiStatusPanel.innerHTML = sources.map((source) => {
        const status = ['ok', 'error', 'unconfigured', 'incomplete'].includes(source.status) ? source.status : 'error';
        return `<article class="api-status-item status-${status}"><span class="api-status-dot" aria-hidden="true"></span><div><strong>${escapeHTML(source.name || 'Источник')}</strong><p>${escapeHTML(source.message || '')}</p></div><small>${statusText[status]}</small></article>`;
      }).join('');
      const working = sources.filter((source) => source.status === 'ok').length;
      const errors = sources.filter((source) => source.status === 'error').length;
      const unconfigured = sources.filter((source) => source.status === 'unconfigured' || source.status === 'incomplete').length;
      let checkedAt = '';
      try { checkedAt = new Intl.DateTimeFormat('ru-RU', { hour: '2-digit', minute: '2-digit' }).format(new Date(data.checked_at)); } catch (_) {}
      ui.apiStatusSummary.textContent = `Проверено в ${checkedAt || 'текущий момент'}: работает ${working} из ${sources.length}; ошибок — ${errors}, не настроено — ${unconfigured}.`;
    } catch (error) {
      ui.apiStatusPanel.innerHTML = `<p class="api-status-error">${escapeHTML(error.message || 'Не удалось проверить подключения.')}</p>`;
      ui.apiStatusSummary.textContent = 'Проверка не завершилась.';
    } finally {
      ui.checkApiButton.disabled = false;
      ui.checkApiButton.innerHTML = '<span aria-hidden="true">◎</span> Проверить подключения';
    }
  }

  function setMatchButtons(selectedKey, busy, succeeded = false) {
    ui.onlineMatchesGrid.querySelectorAll('.match-option-card').forEach((card) => {
      const selected = card.dataset.matchId === selectedKey;
      card.classList.toggle('selected', selected);
      const button = card.querySelector('.match-select-button');
      if (!button) return;
      button.disabled = busy;
      button.innerHTML = busy && selected
        ? 'Подбираю…'
        : (selected && succeeded ? 'Выбрано ✓' : (selected ? 'Повторить' : 'Выбрать <span aria-hidden="true">↗</span>'));
    });
  }

  async function runRecommendationSearch(selectionId, selectionType) {
    if (state.onlineBusy || !state.onlineQuery) return;
    const type = ['itunes', 'spotify', 'youtube', 'deezer'].includes(selectionType) ? selectionType : 'recording';
    const id = type === 'itunes'
      ? String(selectionId || '').replace(/\D/g, '')
      : (type === 'recording' ? safeExternalId(selectionId) : String(selectionId || ''));
    const validId = type === 'itunes'
      ? /^\d+$/.test(id)
      : (type === 'recording'
        ? /^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$/i.test(id)
        : (type === 'youtube' ? /^[A-Za-z0-9_-]{11}$/.test(id) : (type === 'deezer' ? /^\d{1,24}$/.test(id) : /^[A-Za-z0-9]{10,64}$/.test(id))));
    if (!validId) return;
    const selectedKey = `${type}:${id}`;
    state.currentRecommendationData = null;
    syncProviderButtons();

    state.onlineBusy = true;
    setOnlineSearchBusy(true);
    ui.onlineSearchButton.querySelector('.button-label').textContent = 'Подбираю похожие…';
    ui.onlineLoadingTitle.textContent = `Подбираю похожие на: ${state.onlineQuery.track}${state.onlineQuery.artist ? ` — ${state.onlineQuery.artist}` : ''}`;
    ui.onlineLoading.hidden = false;
    ui.onlineError.hidden = true;
    ui.onlineResults.hidden = true;
    setMatchButtons(selectedKey, true);
    let succeeded = false;
    try {
      const params = new URLSearchParams({ track: state.onlineQuery.track, artist: state.onlineQuery.artist });
      if (type === 'itunes') params.set('itunes_id', id);
      else if (type === 'recording') params.set('recording_mbid', id);
      else { params.set('provider', type); params.set('provider_id', id); }
      const response = await fetchWithTimeout(`/api/search?${params.toString()}`, { headers: { Accept: 'application/json', 'X-Sonar-Client': 'sonar-ui-v1' } }, 25000);
      const data = await readSearchApi(response);
      renderOnlineResults(data);
      succeeded = true;
      const reduceMotion = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
      ui.onlineResults.scrollIntoView({ behavior: reduceMotion ? 'auto' : 'smooth', block: 'start' });
    } catch (error) {
      showOnlineError(error);
    } finally {
      state.onlineBusy = false;
      ui.onlineLoading.hidden = true;
      setOnlineSearchBusy(false);
      ui.onlineSearchButton.querySelector('.button-label').textContent = 'Найти запись';
      setMatchButtons(selectedKey, false, succeeded);
    }
  }

  async function runOnlineSearch(options = {}) {
    if (state.onlineBusy) return;
    const titleOnly = Boolean(options.titleOnly);
    const track = normalizeSearchText(ui.onlineTrack.value);
    const displayArtist = normalizeSearchText(ui.onlineArtist.value);
    const artist = titleOnly ? '' : displayArtist;
    if (!track) {
      ui.onlineTrack.setCustomValidity('Введи название трека для поиска.');
      ui.onlineTrack.reportValidity();
      return;
    }
    ui.onlineTrack.setCustomValidity('');
    ui.onlineTrack.value = track;
    ui.onlineArtist.value = displayArtist;
    syncSearchFieldControls();
    if (window.location.protocol === 'file:') {
      ui.onlineError.textContent = 'Открыта автономная копия файла. Для онлайн-поиска запусти start.bat (Windows), start.command (macOS) или start.sh (Linux) — браузер откроется сам. В Arena открой панель Live Preview «Сонар — рабочий сайт».';
      ui.onlineError.hidden = false;
      return;
    }
    state.onlineBusy = true;
    state.onlineQuery = { track, artist, displayArtist, titleOnly: Boolean(titleOnly && displayArtist) };
    state.currentRecommendationData = null;
    syncProviderButtons();
    setOnlineSearchBusy(true);
    ui.onlineSearchButton.querySelector('.button-label').textContent = 'Ищу запись…';
    ui.onlineLoadingTitle.textContent = titleOnly && displayArtist
      ? `Ищу только по названию: ${track}`
      : `Ищу варианты: ${track}${artist ? ` — ${artist}` : ''}`;
    ui.onlineLoading.hidden = false;
    ui.onlineError.hidden = true;
    ui.onlineMatches.hidden = true;
    ui.onlineResults.hidden = true;
    try {
      const params = new URLSearchParams({ track, artist });
      const response = await fetchWithTimeout(`/api/search?${params.toString()}`, { headers: { Accept: 'application/json', 'X-Sonar-Client': 'sonar-ui-v1' } }, 25000);
      const data = await readSearchApi(response);
      rememberSearch(track, artist);
      if (Array.isArray(data.matches)) renderMatchOptions(data);
      else renderOnlineResults(data);
    } catch (error) {
      showOnlineError(error);
    } finally {
      state.onlineBusy = false;
      ui.onlineLoading.hidden = true;
      setOnlineSearchBusy(false);
      ui.onlineSearchButton.querySelector('.button-label').textContent = 'Найти запись';
    }
  }

  async function runOnlineVibeSearch({ useSaved = false } = {}) {
    if (state.onlineBusy) return;
    if (window.location.protocol === 'file:') {
      ui.onlineError.textContent = 'Открыта автономная копия файла. Для онлайн-поиска запусти стартовый файл Сонар или открой Live Preview.';
      ui.onlineError.hidden = false;
      return;
    }
    const profile = onlineVibeProfile();
    if (useSaved && profile.language) profile.use_saved = true;
    state.onlineBusy = true;
    state.onlineQuery = null;
    state.currentRecommendationData = null;
    syncProviderButtons();
    setOnlineSearchBusy(true);
    ui.onlineVibeSearchButton.querySelector('.button-label').textContent = 'Ищу подборку…';
    ui.onlineLoadingTitle.textContent = useSaved ? 'Открываю сохранённую подборку…' : (profile.language ? 'Подбираю музыку и проверяю язык текста в MusicBrainz…' : 'Подбираю музыку по звуковому профилю…');
    ui.onlineLoading.hidden = false;
    ui.onlineError.hidden = true;
    ui.vibeErrorActions.hidden = true;
    ui.onlineMatches.hidden = true;
    ui.onlineResults.hidden = true;
    try {
      const response = await fetchWithTimeout(profile.language ? '/api/vibe-search/start' : '/api/vibe-search', {
        method: 'POST',
        headers: { Accept: 'application/json', 'Content-Type': 'application/json', 'X-Sonar-Client': 'sonar-ui-v1' },
        body: JSON.stringify(profile)
      }, profile.language ? 15000 : 30000);
      let data = await readSearchApi(response);
      if (profile.language) {
        if (!/^[A-Za-z0-9_-]{20,64}$/.test(data.job_id || '')) throw new Error('Сервер не запустил проверку языка. Обнови страницу и попробуй снова.');
        const deadline = Date.now() + 120000;
        while (Date.now() < deadline) {
          await new Promise((resolve) => window.setTimeout(resolve, 1500));
          const check = await fetchWithTimeout(`/api/vibe-search/status?id=${encodeURIComponent(data.job_id)}`, { headers: { Accept: 'application/json', 'X-Sonar-Client': 'sonar-ui-v1' } }, 12000);
          const state = await readSearchApi(check);
          if (state.status === 'error') throw new Error(state.error || 'Не удалось проверить язык песни.');
          if (state.status === 'ready') { data = state.result; break; }
          if (state.status !== 'pending') throw new Error('Сервер вернул неизвестный статус проверки языка.');
        }
        if (!data.results) throw new Error('Проверка языка заняла слишком много времени. Повтори поиск или выбери «Любой язык».');
      }
      renderOnlineResults(data);
      const reduceMotion = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
      ui.onlineResults.scrollIntoView({ behavior: reduceMotion ? 'auto' : 'smooth', block: 'start' });
    } catch (error) {
      showOnlineError(error);
    } finally {
      state.onlineBusy = false;
      ui.onlineLoading.hidden = true;
      setOnlineSearchBusy(false);
      ui.onlineVibeSearchButton.querySelector('.button-label').textContent = 'Искать по звучанию';
    }
  }

  const rerenderVibe = () => { if (state.currentResultsRaw) renderOnlineResults(state.currentResultsRaw, true); };
  [ui.vibeResultGenre, ui.vibeResultYear, ui.vibeHideListened].forEach((control) => control.addEventListener('change', rerenderVibe));
  ui.vibeResetFilters.addEventListener('click', () => { resetVibeFilters(); rerenderVibe(); });
  ui.retryMusicBrainzResult.addEventListener('click', () => runOnlineVibeSearch());
  ui.retryMusicBrainzError.addEventListener('click', () => runOnlineVibeSearch());
  ui.vibeErrorSaved.addEventListener('click', () => runOnlineVibeSearch({ useSaved: true }));
  ui.vibeErrorAnyLanguage.addEventListener('click', () => { ui.onlineVibeLanguage.value = ''; runOnlineVibeSearch(); });
  ui.onlineResultsGrid.addEventListener('click', (event) => {
    const mark = event.target.closest('[data-listened-key]');
    if (mark) {
      const key = mark.dataset.listenedKey;
      state.listenedTracks = state.listenedTracks.includes(key) ? state.listenedTracks.filter((item) => item !== key) : [key, ...state.listenedTracks].slice(0, 2000);
      writeStoredArray(LISTENED_STORAGE_KEY, state.listenedTracks);
      rerenderVibe();
      return;
    }
    const action = event.target.closest('[data-vibe-action]')?.dataset.vibeAction;
    if (action === 'reset-filters') { resetVibeFilters(); rerenderVibe(); }
    if (action === 'adjust') { ui.onlineVibeForm.scrollIntoView({ block: 'center' }); ui.onlineVibeEnergy.focus(); }
    if (action === 'any-language') { ui.onlineVibeLanguage.value = ''; runOnlineVibeSearch(); }
    if (action === 'saved') {
      ui.onlineVibeLanguage.value = state.currentResultsRaw?.input?.language || ui.onlineVibeLanguage.value;
      runOnlineVibeSearch({ useSaved: true });
    }
  });

  ui.onlineSearchForm.addEventListener('submit', (event) => {
    event.preventDefault();
    runOnlineSearch();
  });
  ui.onlineVibeForm.addEventListener('submit', (event) => {
    event.preventDefault();
    runOnlineVibeSearch();
  });
  ui.onlineQueryTrackButton.addEventListener('click', () => setOnlineSearchMode('track'));
  ui.onlineQueryVibeButton.addEventListener('click', () => setOnlineSearchMode('vibe'));
  [ui.onlineVibeEnergy, ui.onlineVibeRhythm, ui.onlineVibeTimbre, ui.onlineVibeHarmony].forEach((input) => {
    input.addEventListener('input', updateOnlineVibeOutputs);
  });
  updateOnlineVibeOutputs();
  setOnlineSearchMode('track');
  ui.versionFilter.addEventListener('change', renderFilteredMatchOptions);
  ui.matchSort.addEventListener('change', renderFilteredMatchOptions);
  ui.resultsViewCards.addEventListener('click', () => setRecommendationView('cards'));
  ui.resultsViewMap.addEventListener('click', () => setRecommendationView('map'));
  ui.relationshipMapReset.addEventListener('click', resetRelationshipMapLayout);
  ui.relationshipMapRotateLeft.addEventListener('click', () => rotateRelationshipMapByStep(-1));
  ui.relationshipMapRotateRight.addEventListener('click', () => rotateRelationshipMapByStep(1));
  bindRelationshipMapRotation();
  ui.listenPlatform.addEventListener('change', () => {
    saveListenPlatformPreference();
    syncListenButtons();
    syncProviderButtons();
  });
  [ui.onlineTrack, ui.onlineArtist].forEach((input) => {
    input.addEventListener('input', () => {
      input.setCustomValidity('');
      syncSearchFieldControls();
      syncProviderButtons();
    });
    input.addEventListener('keydown', (event) => {
      if (event.key !== 'Escape' || !input.value) return;
      event.preventDefault();
      input.value = '';
      input.setCustomValidity('');
      syncSearchFieldControls();
      syncProviderButtons();
    });
  });
  ui.onlineSearchForm.addEventListener('click', (event) => {
    const clearButton = event.target.closest('[data-search-clear]');
    if (!clearButton) return;
    const input = $(clearButton.dataset.searchClear);
    if (!input || state.onlineBusy) return;
    event.preventDefault();
    input.value = '';
    input.setCustomValidity('');
    syncSearchFieldControls();
    syncProviderButtons();
    input.focus();
  });
  ui.onlineMatchesGrid.addEventListener('click', (event) => {
    if (!event.target.closest('[data-search-title-only]')) return;
    runOnlineSearch({ titleOnly: true });
  });
  ui.providerStack.addEventListener('click', (event) => {
    const link = event.target.closest('[data-listen-platform]');
    if (!link) return;
    const platform = link.dataset.listenPlatform;
    if (Object.prototype.hasOwnProperty.call(LISTEN_PLATFORM_LABELS, platform)) {
      ui.listenPlatform.value = platform;
      saveListenPlatformPreference();
      syncListenButtons();
      syncProviderButtons();
    }
  });
  ui.checkApiButton.addEventListener('click', runApiStatusCheck);
  ui.clearHistoryButton.addEventListener('click', () => {
    state.searchHistory = [];
    writeStoredArray(HISTORY_STORAGE_KEY, state.searchHistory);
    renderPersonalLibrary();
  });
  ui.clearFavoritesButton.addEventListener('click', () => {
    state.favorites = [];
    writeStoredArray(FAVORITES_STORAGE_KEY, state.favorites);
    renderPersonalLibrary(); syncFavoriteButtons();
  });
  ui.downloadFavoritesButton.addEventListener('click', () => downloadCsv(state.favorites, 'sonar-favorites.csv'));
  ui.copyRecommendationsButton.addEventListener('click', async () => {
    const current = state.currentRecommendationData;
    if (!current?.results?.length) return;
    const heading = current.recommendation_mode === 'deezer_radio'
      ? `Резервная подборка Deezer Radio для ${current.matched.artist || current.input.artist || ''}`
      : `Подборка Сонар для ${current.matched.title || current.input.track} — ${current.matched.artist || current.input.artist || ''}`;
    showExportFeedback(await copyCollection(current.results, heading) ? 'Ссылки скопированы.' : 'Не удалось скопировать. Разреши доступ к буферу обмена.');
  });
  ui.downloadRecommendationsButton.addEventListener('click', () => {
    const items = state.currentRecommendationData?.results || [];
    if (downloadCsv(items, 'sonar-recommendations.csv')) showExportFeedback('CSV-файл скачан.');
  });
  ui.modeOnlineButton.addEventListener('click', () => setSearchMode('online'));
  ui.modeAudioButton.addEventListener('click', () => setSearchMode('audio'));
  ui.searchButton.addEventListener('click', runSearch);
  loadListenPlatformPreference();
  syncSearchFieldControls();
  syncProviderButtons();
  loadPersonalLibrary();
  renderPersonalLibrary();
  setSearchMode('online');
  renderReference();
  renderLibrary();
  updateControls();
})();
