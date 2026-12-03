// Electronics section: links the numbered parts list to the 3D board model.
// The list works on its own. When the model loads, selecting a part also
// highlights it on the board and moves the camera there.
(() => {
  const viewer = document.querySelector('#board-model');
  const list = document.querySelector('#board-parts');
  if (!viewer || !list) return;

  const items = [...list.querySelectorAll('[data-part]')];
  const resetButton = document.querySelector('#board-reset');
  const flipButton = document.querySelector('#board-flip');
  const hint = document.querySelector('#board-hint');
  const loading = viewer.querySelector('.board-loading');
  const reducedMotion = matchMedia('(prefers-reduced-motion: reduce)').matches;

  const WASH = [0.52, 0.55, 0.5];       // pale tint added to faded parts
  const PATCH_GLOW = [0.5, 0.68, 0.12]; // lime glow on a selected footprint patch
  const groups = new Map();             // id -> marker, target, radius, side
  const original = new Map();           // material -> base colour
  const pins = new Map();               // id -> hotspot button
  let selected = null;
  let flipped = false;

  function titleOf(item) {
    return item.querySelector('.board-part-title').firstChild.textContent.trim();
  }

  // Fade everything except the selected group. Fading lowers a material's own colour
  // and adds a flat pale tint, which also works on the textured board faces.
  // "<group>/patch" materials mark footprints with no 3D part; they show only when selected.
  function paint() {
    for (const [material, colour] of original) {
      const [owner, kind] = material.name.split('/');
      if (kind === 'patch') {
        const shown = owner === selected;
        material.pbrMetallicRoughness.setBaseColorFactor([...colour.slice(0, 3), shown ? 0.8 : 0]);
        material.setEmissiveFactor(shown ? PATCH_GLOW : [0, 0, 0]);
        continue;
      }
      const dim = selected && owner !== selected;
      material.pbrMetallicRoughness.setBaseColorFactor(dim ? [...colour.slice(0, 3).map(value => value * 0.3), colour[3]] : colour);
      material.setEmissiveFactor(dim ? WASH : [0, 0, 0]);
    }
  }

  function moveCamera() {
    const group = groups.get(selected);
    const below = group ? group.side === 'bottom' : flipped;
    const angles = below ? '155deg 128deg' : '25deg 52deg';
    if (group) {
      const distance = Math.max(0.11, group.radius * 4.3);   // fits the group in the 30° view
      viewer.cameraTarget = group.target.map(value => `${value}m`).join(' ');
      viewer.cameraOrbit = `${angles} ${distance}m`;
    } else {
      viewer.cameraTarget = 'auto auto auto';
      viewer.cameraOrbit = `${angles} auto`;
    }
    viewer.fieldOfView = 'auto';
    if (reducedMotion) viewer.jumpCameraToGoal();
  }

  // Show one part (or none) in the list and on the board.
  function select(id) {
    selected = id;
    for (const item of items) {
      const active = item.dataset.part === selected;
      item.classList.toggle('is-active', active);
      item.querySelector('.board-part-toggle').setAttribute('aria-expanded', String(active));
      item.querySelector('.board-part-body').hidden = !active;
      item.querySelector('.board-part-arrow').textContent = active ? '−' : '+';
    }
    for (const [pinId, pin] of pins) pin.classList.toggle('is-active', pinId === selected);
    const group = groups.get(selected);
    if (group) flipped = group.side === 'bottom';
    flipButton.setAttribute('aria-pressed', String(flipped));
    resetButton.disabled = !selected && !flipped;
    if (viewer.loaded) {
      paint();
      moveCamera();
    }
  }

  // The list starts fully open so it reads without JavaScript. Collapse it now.
  list.classList.add('is-interactive');
  for (const item of items) {
    item.querySelector('.board-part-toggle').addEventListener('click', () => {
      select(item.dataset.part === selected ? null : item.dataset.part);
    });
  }
  select(null);

  resetButton.addEventListener('click', () => {
    flipped = false;
    select(null);
  });
  flipButton.addEventListener('click', () => {
    flipped = !flipped;
    select(null);
  });

  function addPins() {
    items.forEach((item, index) => {
      const group = groups.get(item.dataset.part);
      if (!group || pins.has(item.dataset.part)) return;
      const pin = document.createElement('button');
      pin.type = 'button';
      pin.className = 'board-pin';
      pin.slot = `hotspot-${item.dataset.part}`;
      pin.dataset.position = group.marker.map(value => `${value}m`).join(' ');
      pin.dataset.normal = group.side === 'bottom' ? '0m -1m 0m' : '0m 1m 0m';
      pin.dataset.visibilityAttribute = 'visible';   // model-viewer sets data-visible while the marker faces the camera
      pin.textContent = String(index + 1);
      pin.setAttribute('aria-label', `Show ${titleOf(item)} on the board`);
      pin.addEventListener('click', event => {
        event.stopPropagation();
        select(item.dataset.part === selected ? null : item.dataset.part);
      });
      viewer.append(pin);
      pins.set(item.dataset.part, pin);
    });
  }

  // A click (not a drag) on a part selects the group it belongs to.
  let press = null;
  viewer.addEventListener('pointerdown', event => { press = { x: event.clientX, y: event.clientY }; });
  viewer.addEventListener('click', event => {
    if (!viewer.loaded || !press || Math.hypot(event.clientX - press.x, event.clientY - press.y) > 6) return;
    const material = viewer.materialFromPoint(event.clientX, event.clientY);
    const owner = material?.name.split('/')[0];
    if (groups.has(owner) && owner !== selected) select(owner);
  });

  viewer.addEventListener('load', () => {
    original.clear();
    for (const material of viewer.model.materials) {
      original.set(material, [...material.pbrMetallicRoughness.baseColorFactor]);
    }
    loading?.classList.add('hide');
    addPins();
    paint();
    moveCamera();
    viewer.jumpCameraToGoal();
  });
  viewer.addEventListener('error', () => {
    loading?.classList.add('hide');
    if (hint) hint.textContent = 'The 3D board could not be loaded. The list of parts still describes what each group does.';
  });

  fetch('assets/control-board.json?v=revf2')
    .then(response => {
      if (!response.ok) throw new Error('Board data unavailable');
      return response.json();
    })
    .then(data => {
      for (const group of data.groups) groups.set(group.id, group);
      if (viewer.loaded) {
        addPins();
        moveCamera();
      }
    })
    .catch(() => {
      if (hint) hint.textContent = 'Board markers are unavailable. Drag to rotate the board and use the list to read about each part.';
    });
})();
