(() => {
  let panelCount = 0;

  function element(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text) node.textContent = text;
    return node;
  }

  function button(className, text) {
    const node = element('button', className, text);
    node.type = 'button';
    return node;
  }

  function clamp(value, min, max) {
    return Math.min(max, Math.max(min, value));
  }

  function validateControls(controls) {
    if (!Array.isArray(controls)) return [];

    const seen = new Set();
    return controls.filter(control => {
      if (!control || typeof control.clip !== 'string' || !control.clip ||
          typeof control.label !== 'string' || !control.label || seen.has(control.clip) ||
          ![control.min, control.max, control.initial, control.duration].every(Number.isFinite) ||
          control.max <= control.min || control.duration <= 0 ||
          control.initial < control.min || control.initial > control.max) return false;

      seen.add(control.clip);
      return true;
    }).map(control => ({
      ...control,
      step: Number.isFinite(control.step) && control.step > 0 ? control.step : 1,
      unit: typeof control.unit === 'string' ? control.unit : '°',
    }));
  }

  function mount({ viewer, panel, viewport, models = {}, initialMode = 'drivetrain', onDragMode }) {
    if (!viewer || !panel) return null;

    const namespace = `cad-motion-${++panelCount}`;
    const modeControls = new Map(Object.entries(models).map(([key, controls]) => [key, validateControls(controls)]));
    const shell = panel.closest('.viewer-shell');
    const poses = new Map();
    const heading = element('h3', 'cad-motion-heading', 'Motion controls');
    heading.id = `${namespace}-heading`;
    panel.setAttribute('aria-labelledby', heading.id);
    const reset = button('cad-motion-reset', 'Reset pose');
    const header = element('div', 'cad-motion-header');
    header.append(heading, reset);

    const toolbar = element('div', 'cad-motion-toolbar');
    const modes = element('div', 'cad-motion-modes');
    modes.setAttribute('role', 'group');
    modes.setAttribute('aria-label', '3D drag mode');
    const orbit = button('', 'Orbit');
    const drag = button('', 'Drag selected part');
    modes.append(orbit, drag);
    const choice = element('div', 'cad-motion-choice');
    const targetLabel = element('label', '', 'Selected part');
    const target = element('select');
    target.id = `${namespace}-target`;
    targetLabel.htmlFor = target.id;
    choice.append(targetLabel, target);
    toolbar.append(modes, choice);
    toolbar.hidden = !viewport;

    const status = element('p', 'cad-motion-status');
    status.setAttribute('role', 'status');
    const items = element('div', 'cad-motion-items');
    panel.replaceChildren(header, toolbar, status, items);

    let overlay;
    let overlayNote;
    if (viewport) {
      overlay = element('div', 'cad-motion-overlay');
      overlay.setAttribute('aria-hidden', 'true');
      overlay.hidden = true;
      overlayNote = element('span', 'cad-motion-overlay-note');
      overlay.append(overlayNote);
      viewport.append(overlay);
    }

    let mode;
    let controls = [];
    let rows = new Map();
    let selectedClip = '';
    let dragMode = false;
    let activeDrag = null;
    let pauseFrame = 0;
    let hasPose = false;

    function cancelScheduledPause() {
      if (pauseFrame) cancelAnimationFrame(pauseFrame);
      pauseFrame = 0;
    }

    function pauseAfterRender() {
      cancelScheduledPause();
      if (!hasPose || viewer.modelIsVisible === false) return;

      // One complete frame lets model-viewer sample each frozen action before pausing its mixer.
      pauseFrame = requestAnimationFrame(() => {
        pauseFrame = requestAnimationFrame(() => {
          pauseFrame = 0;
          if (viewer.modelIsVisible !== false) viewer.pause();
        });
      });
    }

    function setPose(row, value) {
      if (!row.ready) return;

      const { control } = row;
      const bounded = clamp(value, control.min, control.max);
      const proportion = (bounded - control.min) / (control.max - control.min);
      // model-viewer resets an inactive repeating action at its exact endpoint.
      const time = control.duration * Math.min(proportion, 1 - 1e-7);
      viewer.appendAnimation(control.clip, { time, timeScale: 0, weight: 1, fade: false, warp: false });
      hasPose = true;
      poses.get(mode).set(control.clip, bounded);
      row.input.value = String(bounded);
      const shown = String(Number(bounded.toFixed(3)));
      row.value.textContent = shown + (control.unit === '°' ? '°' : ` ${control.unit}`);
      row.input.setAttribute('aria-valuetext', `${shown} ${control.unit === '°' ? 'degrees' : control.unit}`);
    }

    function stopDrag(event) {
      if (!activeDrag || (event && event.pointerId !== activeDrag.pointerId)) return;
      const { pointerId } = activeDrag;
      activeDrag = null;
      overlay.classList.remove('is-dragging');
      if (overlay.hasPointerCapture(pointerId)) overlay.releasePointerCapture(pointerId);
    }

    function selectPart(clip) {
      const row = rows.get(clip);
      if (!row?.ready) return;

      stopDrag();
      selectedClip = clip;
      target.value = clip;
      if (overlayNote) overlayNote.textContent = `Drag left or right · ${row.control.label}`;
    }

    function setDragMode(enabled) {
      stopDrag();
      dragMode = Boolean(enabled && overlay && rows.get(selectedClip)?.ready);
      orbit.setAttribute('aria-pressed', String(!dragMode));
      drag.setAttribute('aria-pressed', String(dragMode));
      if (overlay) overlay.hidden = !dragMode;
      if (dragMode) onDragMode?.();
    }

    function pointerMove(event) {
      if (!activeDrag || event.pointerId !== activeDrag.pointerId) return;
      const { row, startX, startValue } = activeDrag;
      const { min, max, step } = row.control;
      const raw = startValue + ((event.clientX - startX) / 240) * (max - min);
      const value = clamp(Number((min + Math.round((raw - min) / step) * step).toFixed(6)), min, max);
      if (value === Number(row.input.value)) return;
      setPose(row, value);
      pauseAfterRender();
    }

    if (overlay) {
      overlay.addEventListener('pointerdown', event => {
        const row = rows.get(selectedClip);
        if (!dragMode || !row?.ready || !event.isPrimary || event.button !== 0) return;
        event.preventDefault();
        activeDrag = { row, pointerId: event.pointerId, startX: event.clientX, startValue: Number(row.input.value) };
        overlay.setPointerCapture(event.pointerId);
        overlay.classList.add('is-dragging');
      });
      overlay.addEventListener('pointermove', pointerMove);
      for (const event of ['pointerup', 'pointercancel', 'lostpointercapture']) overlay.addEventListener(event, stopDrag);
    }

    orbit.addEventListener('click', () => setDragMode(false));
    drag.addEventListener('click', () => setDragMode(true));
    target.addEventListener('change', () => selectPart(target.value));
    reset.addEventListener('click', () => {
      stopDrag();
      for (const row of rows.values()) setPose(row, row.control.initial);
      pauseAfterRender();
    });

    function updateAvailability(available, message) {
      for (const [clip, row] of rows) {
        row.ready = available.has(clip);
        row.input.disabled = !row.ready;
        row.option.disabled = !row.ready;
      }
      const first = controls.find(control => available.has(control.clip));
      if (!available.has(selectedClip)) selectedClip = first?.clip ?? '';
      if (selectedClip) selectPart(selectedClip);
      reset.disabled = !first;
      drag.disabled = !first;
      target.disabled = !first;
      status.textContent = message;
      status.hidden = !message;
    }

    function beginLoad(message = 'Loading motion controls…') {
      cancelScheduledPause();
      setDragMode(false);
      hasPose = false;
      updateAvailability(new Set(), message);
    }

    function onLoad(event) {
      if (!viewer.loaded || !controls.length) return;
      if (event?.detail?.url && event.detail.url !== viewer.getAttribute('src')) return;
      const available = new Set(
        typeof viewer.appendAnimation === 'function' ? viewer.availableAnimations : []
      );
      const usable = controls.filter(control => available.has(control.clip));
      let message = '';
      if (!usable.length) message = 'Motion controls are unavailable for this model.';
      else if (usable.length < controls.length) message = 'Some motions are unavailable for this model.';
      updateAvailability(available, message);
      for (const row of rows.values()) {
        setPose(row, poses.get(mode).get(row.control.clip) ?? row.control.initial);
      }
      pauseAfterRender();
    }

    function setMode(key) {
      if (mode === key) return;
      stopDrag();
      mode = key;
      controls = modeControls.get(key) ?? [];
      if (!poses.has(mode)) poses.set(mode, new Map());
      rows = new Map();
      selectedClip = '';
      panel.hidden = !controls.length;
      shell?.classList.toggle('has-motion', controls.length > 0);
      items.replaceChildren();
      target.replaceChildren();

      controls.forEach((control, index) => {
        const id = `${namespace}-joint-${index}`;
        const wrapper = element('div', 'cad-motion-item');
        const label = element('label', '', control.label);
        label.htmlFor = id;
        const value = element('span', 'cad-motion-value', '—');
        value.setAttribute('aria-hidden', 'true');
        const input = element('input');
        input.type = 'range';
        input.id = id;
        input.min = String(control.min);
        input.max = String(control.max);
        input.step = String(control.step);
        input.value = String(poses.get(mode).get(control.clip) ?? control.initial);
        const option = element('option', '', control.label);
        option.value = control.clip;
        const row = { control, input, value, option, ready: false };
        rows.set(control.clip, row);
        input.addEventListener('focus', () => selectPart(control.clip));
        input.addEventListener('input', () => {
          if (!row.ready) return;
          selectPart(control.clip);
          setPose(row, Number(input.value));
          pauseAfterRender();
        });
        wrapper.append(label, value, input);
        target.append(option);
        items.append(wrapper);
      });
      beginLoad();
    }

    viewer.addEventListener('load', onLoad);
    viewer.addEventListener('error', () => beginLoad('Motion controls will be available once the model loads.'));
    viewer.addEventListener('model-visibility', event => {
      if (event.detail?.visible) pauseAfterRender();
    });
    setMode(initialMode);
    if (viewer.loaded) onLoad();
    return { setMode, beginLoad };
  }

  window.LandexMotion = { mount };
})();
